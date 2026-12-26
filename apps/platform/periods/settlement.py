"""已冻结的单店账期结算核对（ACC-595）。"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal

from finance.differences import build_difference_table
from finance.match import (
    MATCH_KEY_FIELDS, SIGN_DEDUCTION, VALID_SIGN_SEMANTICS, MatchedDetail,
    OrderDetail, ReconciliationSnapshot, SettlementDetail, reconcile_snapshot,
)
from finance.precision import money_result, sum_amounts


def _unmatched(row: dict, reason: str) -> dict:
    values = row["values"]
    return {
        "side": row["kind"], "order_no": values.get("order_no"), "record_id": row["record_id"],
        "detail_id": values.get("detail_id"), "currency": values.get("currency"),
        "reason": reason, "refs": [row["id"]],
    }


def _matched(item: MatchedDetail, entries: dict[str, dict]) -> dict:
    left = entries[item.order_record_id]
    right = entries[item.settlement_record_id]
    return {
        "order_no": item.order_no, "detail_id": left["values"].get("detail_id"),
        "order_record_id": left["record_id"], "settlement_record_id": right["record_id"],
        "transaction_type": item.transaction_type, "currency": item.currency, "period": item.period,
        "expected": item.expected_display, "actual": item.actual_display,
        "difference": item.difference_display, "order_rate_version": item.order_rate_version,
        "settlement_rate_version": item.settlement_rate_version, "rate_version": item.rate_version,
        "pending_review": item.pending_review, "refs": [left["id"], right["id"]],
    }


def _excluded(row: dict, period: str) -> str | None:
    values = row["values"]
    if values.get("period") != period:
        return "匹配账期缺失或与所选账期不符"
    if row["kind"] == "actual":
        original, settled = values.get("original_period"), values.get("settlement_period")
        if not original or not settled:
            return "原交易周期或结算周期缺失"
        if original != period or settled != period:
            return f"跨期归属待核对，原交易周期 {original}，结算周期 {settled}"
        if not values.get("amount"):
            return "缺少实际金额"
    elif not values.get("expected_amount"):
        return "缺少预期金额"
    return None


def _total(amounts: list[Decimal | None]) -> str | None:
    if not amounts or None in amounts:
        return None
    return money_result(sum_amounts(value for value in amounts if value is not None)).display


def calculate(rows: list[dict], *, period: str, currency: str) -> dict:
    """只消费已按店铺、批次版本与截点固定的明细。不同币种分别列示。"""
    # 原记录号只在来源内唯一。用台账行号限定回溯范围，保留原记录号供取证。
    entries = {f'{row["id"]} / {row["record_id"]}': row for row in rows
               if row["kind"] in ("expected", "actual")}
    stopped = any(row["kind"] == "actual" and row["values"].get("sign_semantics")
                  not in VALID_SIGN_SEMANTICS for row in entries.values())
    orders, settlements, unmatched = [], [], []
    amounts = defaultdict(list)
    counts = Counter()
    excluded = {}
    blocked = set()
    for key, row in entries.items():
        values = row["values"]
        group = tuple(values.get(field) for field in MATCH_KEY_FIELDS)
        counts[row["kind"], values.get("order_no")] += 1
        if reason := _excluded(row, period):
            excluded[key] = reason
            # 剔除缺额或跨期行不能使其他歧义行变为唯一，尤其是双方均无明细号时。
            blocked.add((group, values.get("detail_id")))
            blocked.add((group, None))

    for key, row in entries.items():
        values = row["values"]
        kind, code = row["kind"], values.get("currency")
        if key in excluded or (stopped and kind == "actual"):
            amounts[kind, code].append(None)
            unmatched.append(_unmatched(row, excluded.get(key, "收扣方向不明，停止对账")))
            continue
        fields = {name: values.get(name) for name in MATCH_KEY_FIELDS}
        fields.update(record_id=key, detail_id=values.get("detail_id"),
                      rate_version=values.get("rate_version"), rate_evidence=values.get("basis"))
        if kind == "expected":
            detail = OrderDetail(**fields, expected_amount=values["expected_amount"])
            value = detail.expected_amount
        else:
            detail = SettlementDetail(**fields, amount=values["amount"],
                                      sign_semantics=values["sign_semantics"])
            value = detail.amount.copy_negate() if detail.sign_semantics == SIGN_DEDUCTION else detail.amount
        amounts[kind, code].append(value)
        group = tuple(values.get(field) for field in MATCH_KEY_FIELDS)
        if stopped:
            unmatched.append(_unmatched(row, "收扣方向不明，停止对账"))
        elif (group, detail.detail_id) in blocked:
            unmatched.append(_unmatched(row, "同键明细存在缺项或跨期，无法唯一配对"))
        elif kind == "expected":
            orders.append(detail)
        else:
            settlements.append(detail)

    snapshot = ReconciliationSnapshot(
        snapshot_id=",".join(str(row["id"]) for row in entries.values()),
        cutoff=period, orders=tuple(orders), settlements=tuple(settlements),
    )
    result = reconcile_snapshot(snapshot)
    unmatched.extend(_unmatched(entries[item.record_id], "；".join(item.reasons))
                     for item in result.unmatched)
    pairs = {item.settlement_record_id: _matched(item, entries) for item in result.matched}
    differences = [
        {**pairs[item.settlement_record_id], "hypothesis": item.hypothesis,
         "next_step": item.next_evidence}
        for item in build_difference_table(result, snapshot).entries
    ]

    # 保留可独立核实的单侧净额。仅在同币种全部配齐时汇总逐行差额。
    incomplete = {item["currency"] for item in unmatched}
    currencies = {code for _, code in amounts if code}
    totals = []
    for code in sorted(currencies, key=lambda c: (c != currency, c)):
        totals.append({
            "currency": code,
            "expected": _total(amounts["expected", code]),
            "actual": _total(amounts["actual", code]),
            "difference": None if code in incomplete or None in incomplete else
                          _total([item.difference for item in result.matched if item.currency == code]),
        })
    status = "待核对" if unmatched or differences else "已对账"
    if stopped or not any(row["kind"] == "actual" for row in entries.values()):
        status = "未对账"
    return {
        "status": status, "totals": totals, "matched": list(pairs.values()),
        "differences": differences, "unmatched": sorted(unmatched, key=lambda item: item["refs"]),
        "expanded": sorted({order for (_, order), n in counts.items() if order and n > 1}),
    }
