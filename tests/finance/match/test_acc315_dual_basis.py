"""ACC-315：同周期并排展示 ERP 销售利润汇总与 Agent 利润桥，不可比项标待核对。

验收原文（specs/assets/FR-048.yaml）：
同周期提供 ERP 销售利润汇总与 Agent 利润桥，输出并排两列与差异说明；
已收款与折后金额无法对齐的项标「不可比，待核对」。
"""

from decimal import Decimal

import pytest

from finance.basis import AmountField
from finance.bridge import calculate_profit_bridge
from finance.match import ErpProfitSummary, compare_profit_bases


def _amounts(received=None):
    items = [
        AmountField("标价销售", "1000", "USD", "订单系统"),
        AmountField("折扣", "50", "USD", "订单系统"),
        AmountField("退款", "100", "USD", "订单系统"),
        AmountField("商品成本", "200", "USD", "ERP"),
        AmountField("平台费", "120", "USD", "平台结算"),
        AmountField("履约费", "80", "USD", "履约系统"),
        AmountField("广告费", "150", "USD", "广告系统"),
    ]
    if received is not None:
        items.append(AmountField("已收款", received, "USD", "支付网关"))
    return items


@pytest.fixture
def agent_bridge():
    return calculate_profit_bridge(_amounts(), as_of="2026-09-01")


def test_acc315_comparable_side_by_side_columns_and_explanation(agent_bridge):
    summary = ErpProfitSummary(
        period="2026-09",
        currency="USD",
        sales_profit="530",
        received_amount="950",
    )
    comparison = compare_profit_bases(agent_bridge, summary, period="2026-09")

    assert comparison.period == "2026-09"
    assert comparison.currency == "USD"
    assert len(comparison.columns) == 2
    assert [column.basis for column in comparison.columns] == [
        "Agent 贡献利润",
        "ERP 销售利润汇总",
    ]
    assert [column.display for column in comparison.columns] == ["300.00", "530.00"]
    assert comparison.agent_profit == Decimal("300")
    assert comparison.agent_profit_display == "300.00"
    assert comparison.erp_profit == Decimal("530")
    assert comparison.erp_profit_display == "530.00"
    assert comparison.difference == Decimal("230")
    assert comparison.difference_display == "230.00"
    assert comparison.comparable is True
    assert comparison.mark is None
    assert "已收款 950.00" in comparison.explanation
    assert "折后金额 950.00" in comparison.explanation
    assert "履约费 80.00" in comparison.explanation
    assert "广告费 150.00" in comparison.explanation
    assert "仅在该假设下成立" in comparison.explanation
    assert [component.name for component in comparison.components] == ["履约费", "广告费"]
    assert sum(component.amount for component in comparison.components) == comparison.difference

    payload = comparison.to_dict()
    assert payload["period"] == "2026-09"
    assert payload["currency"] == "USD"
    assert payload["columns"] == [
        {"basis": "Agent 贡献利润", "value": "300.00", "currency": "USD"},
        {"basis": "ERP 销售利润汇总", "value": "530.00", "currency": "USD"},
    ]
    assert payload["difference"] == "230.00"
    assert payload["comparable"] is True
    assert payload["mark"] is None
    assert "仅在该假设下成立" in payload["explanation"]
    assert payload["components"] == [
        {"name": "履约费", "amount": "80.00"},
        {"name": "广告费", "amount": "150.00"},
    ]


def test_acc315_received_not_aligned_marks_incomparable_pending_review(agent_bridge):
    summary = ErpProfitSummary(
        period="2026-09",
        currency="USD",
        sales_profit="500",
        received_amount="900",
    )
    comparison = compare_profit_bases(agent_bridge, summary, period="2026-09")
    assert comparison.comparable is False
    assert comparison.mark == "不可比，待核对"
    assert "已收款 900.00" in comparison.explanation
    assert "折后金额 950.00" in comparison.explanation
    assert "不可比，待核对" in comparison.explanation
    assert "仅在该假设下成立" not in comparison.explanation
    assert comparison.difference == Decimal("200")
    assert comparison.to_dict()["mark"] == "不可比，待核对"
    assert comparison.to_dict()["comparable"] is False


def test_acc315_missing_received_is_incomparable_with_reason(agent_bridge):
    summary = ErpProfitSummary(
        period="2026-09",
        currency="USD",
        sales_profit="530",
        received_amount=None,
    )
    comparison = compare_profit_bases(agent_bridge, summary, period="2026-09")
    assert comparison.comparable is False
    assert comparison.mark == "不可比，待核对"
    assert "未提供已收款" in comparison.explanation
    assert "不可比，待核对" in comparison.explanation


def test_acc315_currency_mismatch_is_incomparable_with_reason(agent_bridge):
    summary = ErpProfitSummary(
        period="2026-09",
        currency="CNY",
        sales_profit="3800",
        received_amount="950",
    )
    comparison = compare_profit_bases(agent_bridge, summary, period="2026-09")
    assert comparison.comparable is False
    assert comparison.mark == "不可比，待核对"
    assert "币种" in comparison.explanation
    assert "不可比，待核对" in comparison.explanation


def test_acc315_period_mismatch_is_rejected(agent_bridge):
    summary = ErpProfitSummary(
        period="2026-10",
        currency="USD",
        sales_profit="530",
        received_amount="950",
    )
    with pytest.raises(ValueError, match="同一周期"):
        compare_profit_bases(agent_bridge, summary, period="2026-09")


def test_acc315_incomplete_bridge_cannot_compare():
    amounts = [item for item in _amounts() if item.name != "商品成本"]
    incomplete = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert incomplete.status == "incomplete"
    summary = ErpProfitSummary(
        period="2026-09",
        currency="USD",
        sales_profit="530",
        received_amount="950",
    )
    with pytest.raises(ValueError, match="利润桥"):
        compare_profit_bases(incomplete, summary, period="2026-09")


def test_acc315_erp_summary_amount_respects_money_contract():
    # 整数金额按分币解释：53000 分为 530.00 主单位。
    summary = ErpProfitSummary(
        period="2026-09",
        currency="USD",
        sales_profit=53000,
        received_amount=95000,
    )
    assert summary.sales_profit == Decimal("530.00")
    assert summary.received_amount == Decimal("950.00")
    with pytest.raises(ValueError):
        ErpProfitSummary(
            period="2026-09",
            currency="USD",
            sales_profit=530.0,
            received_amount="950",
        )
