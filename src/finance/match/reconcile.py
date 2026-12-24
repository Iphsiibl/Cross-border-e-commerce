"""FR-048 对账匹配：复合键逐条匹配、行膨胀检查与差异表。

匹配键为「订单号 + 交易类型 + 币种 + 周期」。先确认结算金额符号语义（收 / 扣），
再按明细逐条匹配，禁止用结算周期总额直接减订单额。匹配键缺失的记录列为未匹配并说明原因，
不猜测关联。金额差额 = 实际（按符号语义定号）− 预期；缺费率版本只标「待核对」。
只读纯函数，同一快照重复或并发对账结果一致（Q-035）。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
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
_EXPANSION_NOTE = "同一订单对应多条明细（行膨胀）：已逐条匹配并分别比较，不汇总相减"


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


def _rate_version(
    order: OrderDetail, settlement: SettlementDetail
) -> str | None:
    """适用费率版本优先取结算明细，其次取订单明细；两者都缺视为缺费率版本。"""
    settlement_version = _clean_rate_version(settlement.rate_version)
    if settlement_version is not None:
        return settlement_version
    return _clean_rate_version(order.rate_version)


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
    for record in snapshot.settlements:
        semantics = record.sign_semantics
        if semantics is None or (isinstance(semantics, str) and not semantics.strip()):
            missing.append(record.record_id)
        elif not isinstance(semantics, str) or semantics not in VALID_SIGN_SEMANTICS:
            raise ValueError(
                f"结算明细 {record.record_id} 的 sign_semantics 无效：只能是「收」或「扣」"
            )
    if missing:
        joined = "、".join(missing)
        return _stopped(
            snapshot,
            f"金额符号语义未提供（结算记录 {joined}）：核对前须确认金额符号语义为「收」或「扣」",
        )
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
        order_list = sorted(orders_by_key.get(key, ()), key=lambda item: item.record_id)
        settlement_list = sorted(
            settlements_by_key.get(key, ()), key=lambda item: item.record_id
        )
        pair_count = min(len(order_list), len(settlement_list))
        order_no, transaction_type, currency, period = key

        for order, settlement in zip(
            order_list[:pair_count], settlement_list[:pair_count]
        ):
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
                    pending_review=pending_review,
                )
            )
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
                    mark=mark,
                    pending_review=pending_review,
                )
            )

        for order in order_list[pair_count:]:
            reasons = (
                ("未找到匹配的结算明细",)
                if not settlement_list
                else (
                    "行膨胀：同一匹配键下订单明细多于结算明细，"
                    "未配对明细不猜测关联，不汇总相减",
                )
            )
            unmatched.append(
                _unmatched_record("order", order, order.expected_amount, reasons)
            )

        for settlement in settlement_list[pair_count:]:
            if not order_list:
                reasons_list = ["未找到匹配的订单明细"]
                if len(settlement_list) > 1:
                    reasons_list.append("同一匹配键存在多条结算明细（行膨胀），未汇总相减")
                reasons: tuple[str, ...] = tuple(reasons_list)
            else:
                reasons = (
                    "行膨胀：同一匹配键下结算明细多于订单明细，"
                    "未配对明细不猜测关联，不汇总相减",
                )
            unmatched.append(
                _unmatched_record("settlement", settlement, settlement.amount, reasons)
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
