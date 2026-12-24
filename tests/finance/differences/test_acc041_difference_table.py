"""ACC-041：差异表可回溯字段、缺费率只标待核对、缺商品成本标缺明细不按 0 算利润。

验收原文（specs/assets/FR-049.yaml）：
两条差异分别有与无适用费率版本：有版本的给出费率版本与计算差额；
无版本的标注「待核对」且 confirmed_cause 为空，不出现「平台多收费」结论；
缺商品成本的订单在差异表中标注缺明细而不按 0 计算利润。
"""

from decimal import Decimal
import json

import pytest

from finance.differences import (
    MISSING_DETAIL_MARK,
    PENDING_REVIEW_MARK,
    DifferenceMetadata,
    build_difference_table,
)


def _entry(table, order_no, record_id):
    return next(
        entry
        for entry in table.entries
        if entry.source_order_no == order_no and entry.source_record_id == record_id
    )


def test_acc041_two_differences_with_and_without_rate_version(first_batch):
    snapshot, result = first_batch
    table = build_difference_table(result, snapshot)

    assert table.status == "reconciled"
    assert len(table.entries) == 2

    with_rate = _entry(table, "O1", "SET-1-S2")
    assert with_rate.rate_version == "fee-2026.09"
    assert with_rate.pending_review is False
    assert with_rate.expected == Decimal("300")
    assert with_rate.actual == Decimal("280")
    assert with_rate.difference == Decimal("-20")
    assert with_rate.difference_display == "-20.00"
    assert with_rate.unit == "USD"
    assert with_rate.mark is None
    assert with_rate.confirmed_cause is None

    without_rate = _entry(table, "O2", "SET-2-R1")
    assert without_rate.rate_version is None
    assert without_rate.pending_review is True
    assert without_rate.mark == PENDING_REVIEW_MARK
    assert PENDING_REVIEW_MARK in without_rate.marks
    assert without_rate.confirmed_cause is None
    assert without_rate.hypothesis
    assert without_rate.next_evidence
    assert without_rate.difference == Decimal("-15")

    dumped = json.dumps(table.to_dict(), ensure_ascii=False)
    assert "平台多收费" not in dumped
    assert "待核对" in dumped


def test_acc041_zero_difference_and_double_zero_are_not_difference_rows(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order("ORD-ZERO", order_no="O1", expected_amount="100"),
        make_order("ORD-DOUBLE-ZERO", order_no="O2", expected_amount="0"),
        make_order("ORD-REAL", order_no="O3", expected_amount="100"),
    ]
    settlements = [
        make_settlement("SET-ZERO", order_no="O1", amount="100"),
        make_settlement("SET-DOUBLE-ZERO", order_no="O2", amount="0"),
        make_settlement("SET-REAL", order_no="O3", amount="90"),
    ]
    snapshot, result, table = build_scenario(orders, settlements)

    # T-104 已排除零差额；T-105 仍防御性仅列非零差额。
    assert len(result.matched) == 3
    assert [entry.source_order_no for entry in table.entries] == ["O3"]
    assert table.entries[0].difference == Decimal("-10")
    assert table.excluded_zero_count == 0


def test_difference_table_filters_zero_difference_input_defensively(first_batch):
    from dataclasses import replace

    from finance.match import DifferenceRow

    snapshot, result = first_batch
    real = result.differences[0]
    zero_row = replace(
        real,
        expected=Decimal("0"),
        actual=Decimal("0"),
        difference=Decimal("0"),
        order_record_id="ORD-ZERO",
        settlement_record_id="SET-ZERO",
        record_id="SET-ZERO",
    )
    bundled = replace(result, differences=(real, zero_row))
    table = build_difference_table(bundled, snapshot)
    assert [entry.source_record_id for entry in table.entries] == [real.record_id]
    assert table.excluded_zero_count == 1


def test_acc041_missing_product_cost_is_marked_missing_detail_not_zero_profit(
    first_batch,
):
    snapshot, result = first_batch
    table = build_difference_table(
        result,
        snapshot,
        missing_costs={"O2": ("商品成本",)},
    )

    row = _entry(table, "O2", "SET-2-R1")
    assert row.missing_detail is True
    assert row.missing_items == ("商品成本",)
    assert MISSING_DETAIL_MARK in row.marks
    assert row.mark is not None and MISSING_DETAIL_MARK in row.mark
    assert row.missing_detail_note is not None
    assert "商品成本" in row.missing_detail_note
    assert "不按 0 计算利润" in row.missing_detail_note

    data = row.to_dict()
    assert data["missing_detail"] is True
    assert data["missing_items"] == ["商品成本"]
    assert "不按 0 计算利润" in data["missing_detail_note"]
    # 不计算利润，更不输出把缺成本当 0 的利润数字。
    assert "profit" not in data

    table_data = table.to_dict()
    assert table_data["missing_detail_orders"] == ["O2"]
    assert table_data["missing_detail_items"] == ["商品成本"]
    assert table_data["missing_detail_entry_count"] == 1
    assert table_data["missing_detail_order_count"] == 1
    assert "O2" in table_data["required_order_scope"]
    assert "不按 0 计算利润" in table_data["missing_detail_note"]
    assert table_data["missing_details"] == {"O2": ["商品成本"]}


def test_missing_cost_order_without_difference_still_in_required_scope(
    make_order, make_settlement, build_scenario
):
    orders = [make_order("ORD-OK", order_no="O1", expected_amount="100")]
    settlements = [make_settlement("SET-OK", order_no="O1", amount="100")]
    snapshot, result, table = build_scenario(
        orders,
        settlements,
        missing_costs={"O1": ("商品成本",)},
    )
    assert table.entries == ()
    assert table.missing_detail_orders == ("O1",)
    assert table.missing_detail_items == ("商品成本",)
    assert table.missing_detail_entry_count == 0
    assert table.missing_detail_order_count == 1
    assert table.required_order_scope == ("O1",)
    assert table.missing_detail_note is not None
    assert "不按 0 计算利润" in table.missing_detail_note


@pytest.mark.parametrize(
    ("left", "right", "evidence"),
    [("v1", "v2", "ref"), ("v1", None, None)],
)
def test_rate_version_conflict_or_missing_evidence_marks_pending(
    make_order, make_settlement, build_scenario, left, right, evidence
):
    order = make_order(
        "ORD-1", expected_amount="100", rate_version=left, rate_evidence=evidence
    )
    settlement = make_settlement(
        "SET-1", amount="90", rate_version=right, rate_evidence=evidence
    )
    snapshot, result, table = build_scenario([order], [settlement])
    row = table.entries[0]
    assert row.rate_version is None
    assert row.pending_review is True
    assert row.mark == PENDING_REVIEW_MARK
    assert row.confirmed_cause is None
    assert row.hypothesis and row.next_evidence


def test_single_side_rate_version_with_evidence_is_applicable(
    make_order, make_settlement, build_scenario
):
    order = make_order("ORD-1", expected_amount="100", rate_version="v1", rate_evidence="费率表")
    settlement = make_settlement("SET-1", amount="90", rate_version=None)
    snapshot, result, table = build_scenario([order], [settlement])
    row = table.entries[0]
    assert row.rate_version == "v1"
    assert row.pending_review is False
    assert row.mark is None
    assert row.rate_evidence == ("费率表",)


def test_financial_confirmation_only_with_confirmed_by_and_never_on_pending_row(
    first_batch, make_order, make_settlement, build_scenario
):
    snapshot, result = first_batch
    confirmed = DifferenceMetadata(
        order_no="O1",
        record_id="SET-1-S2",
        confirmed_cause="财务核对费率 fee-2026.09 后确认少结算 20.00",
        confirmed_by="财务复核-张某",
    )
    table = build_difference_table(result, snapshot, metadata=(confirmed,))
    row = _entry(table, "O1", "SET-1-S2")
    assert row.confirmed_cause == confirmed.confirmed_cause
    assert row.hypothesis and row.next_evidence

    with pytest.raises(ValueError):
        DifferenceMetadata(
            order_no="O1",
            record_id="SET-1-S2",
            confirmed_cause="缺少确认依据不能形成结论",
        )

    pending_confirmed = DifferenceMetadata(
        order_no="O2",
        record_id="SET-2-R1",
        confirmed_cause="缺费率时擅自认定原因",
        confirmed_by="财务复核-张某",
    )
    with pytest.raises(ValueError):
        build_difference_table(result, snapshot, metadata=(pending_confirmed,))

    assert not any(
        difference.confirmed_cause
        for difference in build_difference_table(result, snapshot).entries
    )

    # 缺适用费率版本的单边输入同样只能标待核对。
    order = make_order("ORD-1", order_no="PX", expected_amount="100", rate_version=None)
    settlement = make_settlement("SET-1", order_no="PX", amount="90", rate_version=None)
    _, _, pending_table = build_scenario([order], [settlement])
    pending_row = pending_table.entries[0]
    assert pending_row.pending_review is True
    assert pending_row.confirmed_cause is None
    assert pending_row.mark == PENDING_REVIEW_MARK


def test_stopped_reconciliation_yields_stopped_difference_table(
    make_order, make_settlement, build_scenario
):
    order = make_order("ORD-1", expected_amount="100")
    settlement = make_settlement("SET-1", amount="90", sign_semantics=None)
    snapshot, result, table = build_scenario([order], [settlement])
    assert result.status == "stopped"
    assert table.status == "stopped"
    assert table.entries == ()
    assert table.stop_reasons
    assert "sign_semantics" in table.required_items
    data = table.to_dict()
    assert data["status"] == "stopped"
    assert data["differences"] == []
