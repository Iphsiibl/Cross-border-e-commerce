"""ACC-303：净销售非正与关键成本缺失时贡献率返回 null 并说明。

验收原文（specs/assets/FR-043.yaml）：
分别从 ACC-028 独立修改一项。退款为 950 和 1000 时，net_sales 分别为 0 和 -50，
contribution_rate 均为 null 并说明「净销售不大于 0」。删除商品成本时，
contribution_profit 与 contribution_rate 均为 null 并说明「关键成本缺失」。
"""

from decimal import Decimal

import pytest

from finance.basis import AmountField
from finance.bridge import calculate_profit_bridge, render_bridge_report


def _replace(amounts, name, value):
    return [
        AmountField(name, value, field.currency, field.source) if field.name == name else field
        for field in amounts
    ]


@pytest.mark.parametrize(
    ("refund", "expected_net", "expected_profit"),
    [("950", Decimal("0"), Decimal("-550")), ("1000", Decimal("-50"), Decimal("-600"))],
)
def test_acc303_non_positive_net_sales_returns_null_rate(
    usd_amounts, refund, expected_net, expected_profit
):
    amounts = _replace(usd_amounts, "退款", refund)
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.net_sales == expected_net
    assert result.contribution_profit == expected_profit
    assert result.contribution_rate is None
    assert result.contribution_rate_exact is None
    assert result.contribution_rate_json is None
    assert any("净销售不大于 0" in note for note in result.notes)
    data = result.to_dict()
    assert data["contribution_rate"] is None
    assert data["contribution_rate_json"] is None
    assert data["net_sales"] == ("0.00" if refund == "950" else "-50.00")
    text = render_bridge_report(result)
    assert "净销售不大于 0" in text
    assert "None" not in text


def test_acc303_missing_cost_returns_null_profit_and_rate(usd_amounts):
    amounts = [field for field in usd_amounts if field.name != "商品成本"]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.status == "incomplete"
    assert result.net_sales == Decimal("850")
    assert result.contribution_profit is None
    assert result.contribution_profit_display is None
    assert result.contribution_rate is None
    assert any("关键成本缺失" in note for note in result.notes)
    assert any("商品成本" in note for note in result.notes)
    assert result.confidence == "数据不完整"
    cost_item = result.bridge_items[3]
    assert cost_item.name == "商品成本"
    assert cost_item.amount is None
    assert cost_item.display is None
    assert cost_item.cents is None
    data = result.to_dict()
    assert data["contribution_profit"] is None
    assert data["contribution_profit_cents"] is None
    assert data["contribution_rate"] is None
    text = render_bridge_report(result)
    assert "关键成本缺失" in text
    assert "None" not in text


def test_acc303_explicit_null_cost_is_missing_not_zero(usd_amounts):
    amounts = [
        AmountField("商品成本", None, "USD", "ERP") if field.name == "商品成本" else field
        for field in usd_amounts
    ]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.contribution_profit is None
    assert result.contribution_rate is None
    assert any("关键成本缺失" in note for note in result.notes)


@pytest.mark.parametrize("missing", ["平台费", "履约费", "广告费"])
def test_missing_cost_item_is_not_replaced_by_zero(usd_amounts, missing):
    amounts = [field for field in usd_amounts if field.name != missing]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.status == "incomplete"
    assert result.net_sales == Decimal("850")
    assert result.contribution_profit is None
    assert result.contribution_rate is None
    assert any("关键成本缺失" in note and missing in note for note in result.notes)


@pytest.mark.parametrize("missing", ["标价销售", "折扣", "退款"])
def test_missing_sales_input_stops_and_names_missing_item(usd_amounts, missing):
    amounts = [field for field in usd_amounts if field.name != missing]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.status == "stopped"
    assert result.net_sales is None
    assert result.contribution_profit is None
    assert result.contribution_rate is None
    assert any(missing in reason for reason in result.stop_reasons)
    assert missing in result.required_items
    assert "不认定" in result.confidence
    assert "None" not in render_bridge_report(result)


@pytest.mark.parametrize("missing", ["标价销售", "折扣", "退款"])
def test_explicit_null_sales_input_stops_and_names_missing_item(usd_amounts, missing):
    amounts = [
        AmountField(missing, None, "USD", "订单系统") if field.name == missing else field
        for field in usd_amounts
    ]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.status == "stopped"
    assert result.net_sales is None
    assert any(missing in reason for reason in result.stop_reasons)


def test_explicit_zero_discount_is_a_real_value(usd_amounts):
    amounts = _replace(usd_amounts, "折扣", "0")
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.status == "computed"
    assert result.net_sales == Decimal("900")
    assert result.contribution_profit == Decimal("350")
    assert result.contribution_rate == "38.89%"


def test_negative_contribution_margin_is_reported(usd_amounts):
    amounts = _replace(usd_amounts, "标价销售", "500")
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.net_sales == Decimal("350")
    assert result.contribution_profit == Decimal("-200")
    assert result.contribution_rate == "-57.14%"


def test_integer_amount_follows_cents_contract():
    # 桥接复用 T-102 金额入口：裸 int 是分币整数（8000 → 80.00），文本是主单位
    amounts = [
        AmountField("标价销售", 100000, "USD", "订单系统"),
        AmountField("折扣", 5000, "USD", "订单系统"),
        AmountField("退款", 10000, "USD", "订单系统"),
        AmountField("商品成本", 20000, "USD", "ERP"),
        AmountField("平台费", 12000, "USD", "平台结算"),
        AmountField("履约费", 8000, "USD", "履约系统"),
        AmountField("广告费", 15000, "USD", "广告系统"),
    ]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.net_sales == Decimal("850")
    assert result.contribution_profit == Decimal("300")
    assert result.contribution_rate == "35.29%"


@pytest.mark.parametrize("day", [None, "", "20260901", "2026-02-29", "2026-9-1"])
def test_required_business_day(usd_amounts, day):
    with pytest.raises(ValueError, match="as_of"):
        calculate_profit_bridge(usd_amounts, as_of=day)


def test_order_currency_inheritance(usd_amounts):
    items = [AmountField("标价销售", "1000", None, "订单"), *usd_amounts[1:]]
    assert calculate_profit_bridge(items, as_of="2026-09-01").status == "stopped"
    assert calculate_profit_bridge(items, as_of="2026-09-01", order_currency="USD").net_sales == 850
    assert calculate_profit_bridge(usd_amounts, as_of="2026-09-01", order_currency="EUR").status == "stopped"


def test_large_sales_and_discount_leave_one_cent(usd_amounts):
    values = {
        "标价销售": "10000000000000000000000000000.00",
        "折扣": "9999999999999999999999999999.99",
    }
    amounts = [AmountField(item.name, values.get(item.name, "0"), "USD") for item in usd_amounts]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")

    assert result.net_sales == Decimal("0.01")
    assert result.contribution_profit == Decimal("0.01")
    assert result.contribution_rate == "100.00%"


def test_all_missing_costs_reported_together(usd_amounts):
    missing = ("商品成本", "平台费", "履约费")
    amounts = [item for item in usd_amounts if item.name not in missing]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")

    assert result.status == "incomplete"
    assert result.net_sales == Decimal("850")
    assert result.contribution_profit is result.contribution_rate is None
    assert result.required_items == missing


@pytest.mark.parametrize("bad_currency", [False, True])
def test_stopped_bridge_lists_all_missing_inputs_in_one_pass(usd_amounts, bad_currency):
    missing = ("折扣", "商品成本", "平台费")
    amounts = [field for field in usd_amounts if field.name not in missing]
    if bad_currency:
        amounts = [
            AmountField(field.name, field.amount, "CNY") if field.name == "广告费" else field
            for field in amounts
        ]

    result = calculate_profit_bridge(amounts, as_of="2026-09-01")

    assert result.status == "stopped"
    assert result.net_sales is result.contribution_profit is result.contribution_rate is None
    for name in missing:
        assert name in result.required_items
        assert any(name in message for message in result.stop_reasons)
    if bad_currency:
        assert any("广告费" in message and "非 USD" in message for message in result.stop_reasons)
