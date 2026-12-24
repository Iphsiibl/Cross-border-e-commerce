"""ACC-031：按复合键关联订单与结算明细，输出匹配结果、未匹配项与差异表。

验收原文（specs/assets/FR-048.yaml）：
输入首批样例的订单明细与结算明细（含一单两次结算、一单一次退款），
按匹配键关联后输出匹配结果、未匹配项与差异表，差异表每条含原单号、原记录 ID、
预期、实际、差额、单位与费率版本；缺费率版本的差异只标记「待核对」。
"""

from decimal import Decimal

from finance.match import reconcile_snapshot


def test_acc031_matches_composite_key_and_reports_unmatched(first_batch_store):
    snapshot = first_batch_store.create_snapshot("2026-09-30")
    result = reconcile_snapshot(snapshot)

    assert result.status == "reconciled"
    assert result.snapshot_id == snapshot.snapshot_id
    assert result.cutoff == "2026-09-30"

    matched = {
        (item.order_no, item.order_record_id, item.settlement_record_id)
        for item in result.matched
    }
    assert matched == {
        ("O1", "ORD-1-S1", "SET-1-S1"),
        ("O1", "ORD-1-S2", "SET-1-S2"),
        ("O2", "ORD-2-R1", "SET-2-R1"),
    }
    assert len(result.differences) == 2

    unmatched = {item.record_id: item for item in result.unmatched}
    assert set(unmatched) == {"SET-X", "SET-NO-ORDER"}
    missing_currency = unmatched["SET-X"]
    assert missing_currency.side == "settlement"
    assert "currency" in "".join(missing_currency.reasons)
    no_order = unmatched["SET-NO-ORDER"]
    assert no_order.side == "settlement"
    assert "未找到匹配的订单明细" in "".join(no_order.reasons)


def test_acc031_difference_rows_have_required_fields(first_batch_store):
    snapshot = first_batch_store.create_snapshot("2026-09-30")
    result = reconcile_snapshot(snapshot)
    by_record = {row.record_id: row for row in result.differences}
    assert set(by_record) == {"SET-1-S2", "SET-2-R1"}

    first = next(row for row in result.matched if row.settlement_record_id == "SET-1-S1")
    assert first.order_no == "O1"
    assert first.order_record_id == "ORD-1-S1"
    assert first.settlement_record_id == "SET-1-S1"
    assert first.expected == Decimal("600")
    assert first.actual == Decimal("600")
    assert first.difference == Decimal("0")
    assert first.expected_display == "600.00"
    assert first.actual_display == "600.00"
    assert first.difference_display == "0.00"
    assert first.unit == "USD"
    assert first.rate_version == "fee-2026.09"
    assert first.pending_review is False

    second = by_record["SET-1-S2"]
    assert second.order_no == "O1"
    assert second.record_id == "SET-1-S2"
    assert second.expected == Decimal("300")
    assert second.actual == Decimal("280")
    # 差额 = 实际 − 预期
    assert second.difference == Decimal("-20")
    assert second.difference_display == "-20.00"
    assert second.rate_version == "fee-2026.09"
    assert second.pending_review is False

    # 退款金额大小 115 按「扣」语义记为 −115，预期 −100，差额 −15。
    refund = by_record["SET-2-R1"]
    assert refund.order_no == "O2"
    assert refund.record_id == "SET-2-R1"
    assert refund.expected == Decimal("-100")
    assert refund.actual == Decimal("-115")
    assert refund.difference == Decimal("-15")
    assert refund.unit == "USD"
    assert refund.rate_version is None
    assert refund.pending_review is True
    assert refund.mark == "待核对"
    as_dict = refund.to_dict()
    assert as_dict["order_no"] == "O2"
    assert as_dict["record_id"] == "SET-2-R1"
    assert as_dict["expected"] == "-100.00"
    assert as_dict["actual"] == "-115.00"
    assert as_dict["difference"] == "-15.00"
    assert as_dict["unit"] == "USD"
    assert as_dict["rate_version"] is None
    assert as_dict["mark"] == "待核对"


def test_acc031_each_expected_and_settlement_detail_used_once(first_batch_store):
    snapshot = first_batch_store.create_snapshot("2026-09-30")
    result = reconcile_snapshot(snapshot)
    order_ids = [item.order_record_id for item in result.matched]
    settlement_ids = [item.settlement_record_id for item in result.matched]
    assert len(order_ids) == len(set(order_ids))
    assert len(settlement_ids) == len(set(settlement_ids))
    assert len({row.record_id for row in result.differences}) == len(result.differences)
    assert result.row_expansion_flag is True
    assert result.to_dict()["snapshot_id"] == snapshot.snapshot_id
