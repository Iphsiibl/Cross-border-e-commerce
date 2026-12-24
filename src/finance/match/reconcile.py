"""FR-048 对账匹配：复合键逐条匹配、行膨胀检查与差异表。

匹配键为「订单号 + 交易类型 + 币种 + 周期」。先确认结算金额符号语义（收 / 扣），
再按明细逐条匹配，禁止用结算周期总额直接减订单额。匹配键缺失的记录列为未匹配并说明原因，
不猜测关联。金额差额 = 实际（按符号语义定号）− 预期；缺费率版本只标「待核对」。
只读纯函数，同一快照重复或并发对账结果一致（Q-035）。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence, Iterator
from decimal import Decimal

from finance.precision import sum_amounts

from .model import (
    MATCH_KEY_FIELDS,
    PENDING_REVIEW_MARK,
    SIGN_DEDUCTION,
    SIGN_RECEIPT,
    VALID_SIGN_SEMANTICS,
    DifferenceRow,
    MatchedDetail,
    OrderDetail,
    ReconciliationResult,
    ReconciliationSnapshot,
    RowExpansionEntry,
    SettlementDetail,
    UnmatchedDetail,
)

_KEY_MISSING_PREFIX = "匹配键缺失："
_EXPANSION_NOTE = "同一订单对应多条明细（行膨胀）：按可核实的明细逐条比较，不汇总相减"


def _key_problem_fields(record: OrderDetail | SettlementDetail) -> tuple[str, ...]:
    problems: list[str] = []
    for field in MATCH_KEY_FIELDS:
        value = getattr(record, field)
        if not isinstance(value, str) or not value.strip():
            problems.append(field)
    return tuple(problems)


def _key_of(record: OrderDetail | SettlementDetail) -> tuple[str, str, str, str]:
    return (
        record.order_no,  # type: ignore[return-value]
        record.transaction_type,  # type: ignore[return-value]
        record.currency,  # type: ignore[return-value]
        record.period,  # type: ignore[return-value]
    )


def _optional_text(value: str | None) -> str | None:
    if isinstance(value, str) and value.strip():
        return value
    return None


def _clean_rate_version(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("费率版本必须是字符串或 null")
    stripped = value.strip()
    return stripped or None


def _rate_version(order: OrderDetail, settlement: SettlementDetail) -> str | None:
    order_version = _clean_rate_version(order.rate_version)
    settlement_version = _clean_rate_version(settlement.rate_version)
    if order_version and settlement_version:
        return order_version if order_version == settlement_version else None
    if order_version and _optional_text(order.rate_evidence):
        return order_version
    if settlement_version and _optional_text(settlement.rate_evidence):
        return settlement_version
    return None


def _pair_details(
    orders: list[OrderDetail],
    settlements: list[SettlementDetail],
    unmatched: list[UnmatchedDetail],
) -> Iterator[tuple[OrderDetail, SettlementDetail]]:
    multiple = len(orders) > 1 or len(settlements) > 1
    by_order = defaultdict(list)
    by_settlement = defaultdict(list)
    for order in orders:
        by_order[_optional_text(order.detail_id)].append(order)
    for settlement in settlements:
        by_settlement[_optional_text(settlement.detail_id)].append(settlement)
    for detail_id in sorted(by_order.keys() | by_settlement.keys(), key=lambda value: value or ""):
        left = by_order[detail_id]
        right = by_settlement[detail_id]
        if not orders:
            reason = "未找到匹配的订单明细"
        elif not settlements:
            reason = "未找到匹配的结算明细"
        elif multiple and detail_id is None:
            reason = "行膨胀：缺共同明细标识，无法确定对应关系"
        elif len(left) > 1 or len(right) > 1:
            reason = "行膨胀：共同明细标识重复，无法唯一配对"
        elif not left or not right:
            reason = "行膨胀：未找到对应明细标识" if multiple else "明细标识不一致或缺失"
        else:
            yield left[0], right[0]
            continue
        for order in left:
            unmatched.append(_unmatched_record("order", order, order.expected_amount, [reason]))
        for settlement in right:
            unmatched.append(_unmatched_record("settlement", settlement, settlement.amount, [reason]))


def _stopped(snapshot: ReconciliationSnapshot, reason: str) -> ReconciliationResult:
    return ReconciliationResult(
        snapshot_id=snapshot.snapshot_id,
        cutoff=snapshot.cutoff,
        status="stopped",
        matched=(),
        unmatched=(),
        row_expansion_flag=False,
        row_expansion=(),
        differences=(),
        stop_reasons=(reason,),
        required_items=("sign_semantics",),
    )


def _check_sign_semantics(snapshot: ReconciliationSnapshot) -> ReconciliationResult | None:
    missing: list[str] = []
    invalid: list[str] = []
    for record in snapshot.settlements:
        semantics = record.sign_semantics
        if semantics is None or (isinstance(semantics, str) and not semantics.strip()):
            missing.append(record.record_id)
        elif not isinstance(semantics, str) or semantics not in VALID_SIGN_SEMANTICS:
            invalid.append(record.record_id)
    invalid_message = f"结算明细 {'、'.join(invalid)} 的 sign_semantics 无效：只能是「收」或「扣」"
    if missing:
        joined = "、".join(missing)
        return _stopped(
            snapshot,
            f"金额符号语义未提供（结算记录 {joined}）：核对前须确认金额符号语义为「收」或「扣」"
            + (f"；{invalid_message}" if invalid else ""),
        )
    if invalid:
        raise ValueError(invalid_message)
    return None


def _unmatched_record(
    side: str,
    record: OrderDetail | SettlementDetail,
    amount: Decimal,
    reasons: Sequence[str],
) -> UnmatchedDetail:
    return UnmatchedDetail(
        side=side,
        record_id=record.record_id,
        order_no=_optional_text(record.order_no),
        transaction_type=_optional_text(record.transaction_type),
        currency=_optional_text(record.currency),
        period=_optional_text(record.period),
        amount=amount,
        reasons=tuple(reasons),
    )


def reconcile_snapshot(snapshot: ReconciliationSnapshot) -> ReconciliationResult:
    """对固定快照执行 FR-048 对账匹配与差异比较。只读，无共享可变状态。"""
    if not isinstance(snapshot, ReconciliationSnapshot):
        raise TypeError("reconcile_snapshot 只接受 finance.match.ReconciliationSnapshot")

    stopped = _check_sign_semantics(snapshot)
    if stopped is not None:
        return stopped

    orders_by_key: dict[tuple[str, str, str, str], list[OrderDetail]] = {}
    settlements_by_key: dict[tuple[str, str, str, str], list[SettlementDetail]] = {}
    unmatched: list[UnmatchedDetail] = []

    for order in snapshot.orders:
        problems = _key_problem_fields(order)
        if problems:
            unmatched.append(
                _unmatched_record(
                    "order",
                    order,
                    order.expected_amount,
                    [f"{_KEY_MISSING_PREFIX}{field}" for field in problems],
                )
            )
        else:
            orders_by_key.setdefault(_key_of(order), []).append(order)

    for settlement in snapshot.settlements:
        problems = _key_problem_fields(settlement)
        if problems:
            unmatched.append(
                _unmatched_record(
                    "settlement",
                    settlement,
                    settlement.amount,
                    [f"{_KEY_MISSING_PREFIX}{field}" for field in problems],
                )
            )
        else:
            settlements_by_key.setdefault(_key_of(settlement), []).append(settlement)

    # 行膨胀检查：按订单号统计预期与结算明细条数，一单多条即标记，仍逐条比较。
    order_counts: Counter[str] = Counter(
        record.order_no
        for records in orders_by_key.values()
        for record in records
    )
    settlement_counts: Counter[str] = Counter(
        record.order_no
        for records in settlements_by_key.values()
        for record in records
    )
    expansion_entries: list[RowExpansionEntry] = []
    for order_no in sorted(set(order_counts) | set(settlement_counts)):
        order_count = order_counts.get(order_no, 0)
        settlement_count = settlement_counts.get(order_no, 0)
        if order_count > 1 or settlement_count > 1:
            expansion_entries.append(
                RowExpansionEntry(
                    order_no=order_no,
                    order_count=order_count,
                    settlement_count=settlement_count,
                    note=_EXPANSION_NOTE,
                )
            )

    matched: list[MatchedDetail] = []
    differences: list[DifferenceRow] = []

    for key in sorted(set(orders_by_key) | set(settlements_by_key)):
        order_no, transaction_type, currency, period = key
        pairs = _pair_details(orders_by_key.get(key, []), settlements_by_key.get(key, []), unmatched)
        for order, settlement in pairs:
            actual = (
                settlement.amount
                if settlement.sign_semantics == SIGN_RECEIPT
                else sum_amounts([settlement.amount.copy_negate()])
            )
            expected = order.expected_amount
            difference = sum_amounts([actual, expected.copy_negate()])
            rate_version = _rate_version(order, settlement)
            pending_review = rate_version is None
            mark = PENDING_REVIEW_MARK if pending_review else None

            matched.append(
                MatchedDetail(
                    order_no=order_no,
                    order_record_id=order.record_id,
                    settlement_record_id=settlement.record_id,
                    transaction_type=transaction_type,
                    currency=currency,
                    period=period,
                    expected=expected,
                    actual=actual,
                    difference=difference,
                    unit=currency,
                    rate_version=rate_version,
                    order_rate_version=_clean_rate_version(order.rate_version),
                    settlement_rate_version=_clean_rate_version(settlement.rate_version),
                    pending_review=pending_review,
                )
            )
            if difference == 0:
                continue
            differences.append(
                DifferenceRow(
                    order_no=order_no,
                    record_id=settlement.record_id,
                    order_record_id=order.record_id,
                    settlement_record_id=settlement.record_id,
                    transaction_type=transaction_type,
                    currency=currency,
                    period=period,
                    expected=expected,
                    actual=actual,
                    difference=difference,
                    unit=currency,
                    rate_version=rate_version,
                    order_rate_version=_clean_rate_version(order.rate_version),
                    settlement_rate_version=_clean_rate_version(settlement.rate_version),
                    mark=mark,
                    pending_review=pending_review,
                )
            )

    unmatched.sort(
        key=lambda item: (
            item.side,
            item.order_no or "",
            item.transaction_type or "",
            item.currency or "",
            item.period or "",
            item.record_id,
        )
    )

    return ReconciliationResult(
        snapshot_id=snapshot.snapshot_id,
        cutoff=snapshot.cutoff,
        status="reconciled",
        matched=tuple(matched),
        unmatched=tuple(unmatched),
        row_expansion_flag=bool(expansion_entries),
        row_expansion=tuple(expansion_entries),
        differences=tuple(differences),
        stop_reasons=(),
        required_items=(),
    )
