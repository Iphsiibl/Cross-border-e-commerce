"""退款两种归属与同币种费用守恒。"""
from decimal import Decimal, localcontext
from types import SimpleNamespace

import pytest

from periods.analysis import summarize


def example():
    refund = dict(transaction_type="退款", original_period="2026-11", settlement_period="2026-12",
                  order_no="O1", currency="USD", amount="90", sign_semantics="扣")
    rows = [dict(id=1, kind="actual", values=refund), dict(id=2, kind="expected", values=refund)]
    for pk, amount, currency in [(3, "10.0001", "USD"), (4, "50", "USD"), (5, "2", "CNY")]:
        rows.append(dict(id=pk, kind="fees", values=dict(amount=amount, currency=currency,
                                                         fee_type="ad_fee", basis="订单凭证")))
    return SimpleNamespace(rows=rows, profit={"unallocated": [{"id": 3, "reason": "待确认"}]})


CHANGE = dict(ref=3, amount="3.1122", rule="广告费明细凭证", reason="确认部分金额")


def test_separate_refund_views_and_exact_balance():
    item = example()
    with localcontext() as ctx:
        ctx.prec = 3
        report = summarize(item, [dict(CHANGE, amount="1"), CHANGE])
    old, = report["refunds"]["orders"]
    actual, = report["refunds"]["settlements"]
    assert old["month"] == "2026-11" and actual["month"] == "2026-12"
    assert old["settlement_period"] == actual["settlement_period"] == "2026-12"
    assert old["ref"] == actual["ref"] == 1 and Decimal(old["amount"]) == -90
    assert report["fees"][0]["rule"] == CHANGE["rule"] and report["fees"][0]["adjustable"]
    assert not report["fees"][1]["adjustable"]
    totals = {row["currency"]: row for row in report["totals"]}
    assert Decimal(totals["USD"]["allocated"]) == Decimal("53.1122")
    assert Decimal(totals["USD"]["unallocated"]) == Decimal("6.8879")
    assert Decimal(totals["CNY"]["original"]) == 2
    for row in report["fees"] + report["totals"]:
        assert Decimal(row["allocated"]) + Decimal(row["unallocated"]) == Decimal(row["original"])
    assert Decimal(summarize(item, [])["fees"][0]["allocated"]) == 0


@pytest.mark.parametrize("invalid", [dict(rule=" "), dict(reason=""), dict(ref=4), dict(ref=9),
                                    dict(amount="-1"), dict(amount="1e0"), dict(amount=1),
                                    dict(amount="10.00011"), dict(amount="NaN")])
def test_reject_illegal_changes(invalid):
    with pytest.raises(ValueError):
        summarize(example(), [CHANGE | invalid])


def test_missing_inputs_never_filled():
    item = example()
    item.rows[0]["values"].update(sign_semantics=None, original_period=None)
    item.rows[2]["values"]["amount"] = None
    report = summarize(item, [])
    assert report["fees"][0]["original"] is None and not report["fees"][0]["adjustable"]
    assert report["refunds"]["orders"][0]["month"] is None
    assert report["refunds"]["settlements"][0]["amount"] is None
    with pytest.raises(ValueError):
        summarize(item, [CHANGE])
