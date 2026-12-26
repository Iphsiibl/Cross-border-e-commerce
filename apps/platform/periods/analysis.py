"""按快照原币记录分摊，两个退款视图各自引用同一笔实际结算。"""
from collections import defaultdict
from decimal import Decimal

from finance.match import SIGN_DEDUCTION, VALID_SIGN_SEMANTICS
from finance.precision import parse_text, sum_amounts


def _refund(row):
    values = row["values"]
    sign = values.get("sign_semantics")
    amount = None
    if sign in VALID_SIGN_SEMANTICS and values.get("amount"):
        value = parse_text(values["amount"]).exact
        amount = format(value.copy_negate() if sign == SIGN_DEDUCTION else value, "f")
    return dict(ref=row["id"], amount=amount, order_no=values.get("order_no"),
                currency=values.get("currency"), original_period=values.get("original_period"),
                settlement_period=values.get("settlement_period"))


def _fee(row, pending, changes):
    values, ref = row["values"], row["id"]
    currency, raw = values.get("currency"), values.get("amount")
    original = parse_text(raw).exact if raw else None
    adjustable = ref in pending and original is not None and bool(currency)
    reason = pending.get(ref, "")
    rule = "" if ref in pending else values.get("basis")
    allocated = Decimal(0) if adjustable else original
    if not currency:
        allocated = None
    for change in changes:
        if not adjustable or not isinstance(change.get("amount"), str):
            raise ValueError
        rule, reason = change.get("rule"), change.get("reason")
        if not all(isinstance(v, str) and v.strip() for v in (rule, reason)):
            raise ValueError
        allocated = parse_text(change["amount"]).exact
        if not min(0, original) <= allocated <= max(0, original):
            raise ValueError
    balance = None if allocated is None else sum_amounts([original, allocated.copy_negate()])
    return dict(ref=ref, fee_type=values.get("fee_type"), currency=currency,
                adjustable=adjustable, rule=rule, reason=reason, original=raw or None,
                allocated=format(allocated, "f") if allocated is not None else None,
                unallocated=format(balance, "f") if balance is not None else None)


def summarize(snapshot, changes: list[dict]) -> dict:
    pending = {item["id"]: item["reason"] for item in snapshot.profit["unallocated"]}
    adjustments = defaultdict(list)
    for change in changes:
        if type(change.get("ref")) is not int:
            raise ValueError
        adjustments[change["ref"]].append(change)
    refunds = {"orders": [], "settlements": []}
    fees, totals = [], []
    groups = defaultdict(list)
    for row in snapshot.rows:
        if row["kind"] == "actual" and row["values"].get("transaction_type") == "退款":
            refund = _refund(row)
            refunds["orders"].append(dict(refund, month=refund["original_period"]))
            refunds["settlements"].append(dict(refund, month=refund["settlement_period"]))
        if row["kind"] == "fees":
            item = _fee(row, pending, adjustments.pop(row["id"], []))
            fees.append(item)
            if item["currency"]:
                groups[item["currency"]].append(item)
    if adjustments:
        raise ValueError
    for currency, items in groups.items():
        total = {"currency": currency}
        for field in ("original", "allocated", "unallocated"):
            amounts = [item[field] for item in items]
            total[field] = None if None in amounts else format(sum_amounts(map(Decimal, amounts)), "f")
        totals.append(total)
    return dict(refunds=refunds, fees=fees, totals=totals)
