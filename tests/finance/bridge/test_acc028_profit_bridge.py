"""ACC-028：单笔利润桥净销售 850、贡献利润 300、贡献率 35.29%。

验收原文（specs/assets/FR-043.yaml）：
输入标价 1000、折扣 50、退款 100、成本 200 USD、平台费 120、履约费 80、
广告费 150，返回 net_sales=850、contribution_profit=300、contribution_rate=35.29%，
利润桥列出标价销售及六个扣减项。
"""

from decimal import Decimal

from finance.basis import AmountField, DeductionStatus
from finance.bridge import calculate_profit_bridge, render_bridge_report

DEDUCTED = DeductionStatus.DEDUCTED
UNKNOWN = DeductionStatus.UNKNOWN


def test_acc028_returns_expected_values_for_usd_cost(usd_amounts):
    result = calculate_profit_bridge(usd_amounts, as_of="2026-09-01")
    assert result.status == "computed"
    assert result.net_sales == Decimal("850")
    assert result.net_sales_display == "850.00"
    assert result.contribution_profit == Decimal("300")
    assert result.contribution_profit_display == "300.00"
    assert result.contribution_rate == "35.29%"
    assert result.cost_conversion.ok
    assert result.cost_conversion.native_usd is True
    assert result.cost_conversion.usd_cost == Decimal("200")
    assert result.cost_conversion.usd_cost_display == "200.00"
    assert result.cost_conversion.metadata is None


def test_acc028_bridge_lists_price_and_six_deductions(usd_amounts):
    result = calculate_profit_bridge(usd_amounts, as_of="2026-09-01")
    assert [item.name for item in result.bridge_items] == [
        "标价销售",
        "折扣",
        "退款",
        "商品成本",
        "平台费",
        "履约费",
        "广告费",
    ]
    assert [item.kind for item in result.bridge_items] == ["base"] + ["deduction"] * 6
    assert [item.display for item in result.bridge_items] == [
        "1000.00",
        "50.00",
        "100.00",
        "200.00",
        "120.00",
        "80.00",
        "150.00",
    ]
    assert all(item.amount is not None for item in result.bridge_items)
    assert all(item.cents is not None for item in result.bridge_items)


def test_acc028_cny_cost_with_saved_rate_matches_usd_sample(cny_amounts, sample_rate):
    result = calculate_profit_bridge(cny_amounts, sample_rate, as_of="2026-09-01")
    assert result.status == "computed"
    assert result.net_sales == Decimal("850")
    assert result.contribution_profit == Decimal("300")
    assert result.contribution_rate == "35.29%"
    conversion = result.cost_conversion
    assert conversion.ok
    assert conversion.native_usd is False
    assert conversion.usd_cost == Decimal("200")
    assert conversion.usd_cost_display == "200.00"
    assert conversion.original_amount == Decimal("1400")
    assert conversion.original_currency == "CNY"
    metadata = conversion.metadata
    assert metadata is not None
    assert metadata.rate == Decimal("7")
    assert metadata.direction == "1 USD = rate CNY"
    assert metadata.date == "2026-09-01"
    assert metadata.source == "订单保存汇率"
    assert result.bridge_items[3].display == "200.00"


def test_acc028_outputs_scope_note_confidence_and_deduction_table(
    cny_amounts, sample_rate, first_batch_definitions
):
    result = calculate_profit_bridge(
        cny_amounts, sample_rate, definitions=first_batch_definitions, as_of="2026-09-01")
    assert "净销售 = 标价销售 − 折扣 − 退款" in result.scope_note
    assert "贡献利润 = 净销售 − 商品成本 − 平台费 − 履约费 − 广告费" in result.scope_note
    assert "贡献率 = 贡献利润 ÷ 净销售" in result.scope_note
    assert result.confidence == "可复算"
    table = result.deduction_table
    assert table is not None
    statuses = {item.field: item.status for item in table.items}
    assert statuses["折扣"] is DEDUCTED
    assert statuses["退款"] is DEDUCTED
    assert statuses["商品成本"] is DEDUCTED
    assert statuses["平台费"] is DEDUCTED
    assert statuses["履约费"] is DEDUCTED
    assert statuses["广告费"] is DEDUCTED
    assert statuses["管理费"] is UNKNOWN
    assert statuses["头程"] is UNKNOWN
    assert result.basis_report is not None


def test_acc028_render_report_is_human_readable(cny_amounts, sample_rate):
    result = calculate_profit_bridge(cny_amounts, sample_rate, as_of="2026-09-01")
    text = render_bridge_report(result)
    for expected in (
        "850.00",
        "300.00",
        "35.29%",
        "200.00",
        "1000.00",
        "1 USD = 7 CNY",
        "订单保存汇率",
        "2026-09-01",
        "标价销售",
        "履约费",
        "广告费",
    ):
        assert expected in text
    assert "None" not in text


def test_acc028_json_contract(cny_amounts, sample_rate):
    result = calculate_profit_bridge(cny_amounts, sample_rate, as_of="2026-09-01")
    data = result.to_dict()
    assert data["status"] == "computed"
    assert data["net_sales"] == "850.00"
    assert data["net_sales_cents"] == 85000
    assert data["contribution_profit"] == "300.00"
    assert data["contribution_profit_cents"] == 30000
    assert data["contribution_rate"] == "35.29%"
    assert data["contribution_rate_json"]["value"] == 35.29
    assert data["contribution_rate_json"]["unit"] == "%"
    assert data["contribution_rate_json"]["note"] == "仅展示，不用于记账"
    assert [item["name"] for item in data["profit_bridge"]] == [
        "标价销售",
        "折扣",
        "退款",
        "商品成本",
        "平台费",
        "履约费",
        "广告费",
    ]
    conversion = data["cost_conversion"]
    assert conversion["ok"] is True
    assert conversion["usd_cost"] == "200.00"
    assert conversion["metadata"]["rate"] == "7"
    assert conversion["metadata"]["direction"] == "1 USD = rate CNY"
    assert conversion["metadata"]["date"] == "2026-09-01"
    assert conversion["metadata"]["source"] == "订单保存汇率"
    assert data["erp_comparison"] is None
    assert data["rate_impact"] is None
    assert data["as_of"] == "2026-09-01"
    assert data["deduction_table"]["title"] == "贡献利润·Agent 口径"


def test_bridge_rejects_duplicate_amount_names(usd_amounts):
    import pytest

    amounts = [*usd_amounts, AmountField("退款", "1", "USD", "订单系统")]
    with pytest.raises(ValueError):
        calculate_profit_bridge(amounts, as_of="2026-09-01")


def test_as_of_is_kept_in_result(usd_amounts):
    result = calculate_profit_bridge(usd_amounts, as_of="2026-09-01")
    assert result.as_of == "2026-09-01"
    assert result.to_dict()["as_of"] == "2026-09-01"
