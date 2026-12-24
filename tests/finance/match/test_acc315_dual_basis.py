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
    assert comparison.difference is None
    assert comparison.to_dict()["difference"] is None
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


def test_matching_request_and_erp_cannot_relabel_bridge_from_other_month():
    bridge = calculate_profit_bridge(_amounts(), as_of="2026-09-30")
    erp = ErpProfitSummary("2026-10", "USD", "530", "950")
    result = compare_profit_bases(bridge, erp, period="2026-10")
    assert not result.comparable and result.difference is None
    assert result.agent_profit == 300 and result.erp_profit == 530
    assert result.mark == "不可比，待核对" and "观察日" in result.explanation


def test_explicit_bridge_period_checked_independently_of_observation_day(agent_bridge):
    erp = ErpProfitSummary("2026-09", "USD", "530", "950")
    result = compare_profit_bases(agent_bridge, erp, period="2026-09", agent_period="2026-08")
    assert not result.comparable and "2026-08" in result.explanation
    assert result.difference is None


def test_acc315_period_mismatch_is_incomparable(agent_bridge):
    summary = ErpProfitSummary(
        period="2026-10",
        currency="USD",
        sales_profit="530",
        received_amount="950",
    )
    result = compare_profit_bases(agent_bridge, summary, period="2026-09")
    assert result.difference is None and "周期" in result.explanation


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
    result = compare_profit_bases(incomplete, summary, period="2026-09")
    assert result.agent_profit is None and result.difference is None
    assert result.erp_profit == 530 and "商品成本" in result.explanation
    assert result.to_dict()["columns"][0]["value"] is None


def test_q078_missing_discount_keeps_erp_column():
    bridge = calculate_profit_bridge([item for item in _amounts() if item.name != "折扣"], as_of="2026-09-01")
    result = compare_profit_bases(bridge, ErpProfitSummary("2026-09", "USD", "530", "950"), period="2026-09")
    assert result.mark == "不可比，待核对"
    assert result.agent_profit is None and result.difference is None
    assert result.erp_profit == 530 and "折扣" in result.explanation


def test_q078_unverified_cross_period_refund_blocks_arithmetic(agent_bridge):
    summary = ErpProfitSummary("2026-09", "USD", "530", "950", refund_periods=(("2026-08", "2026-09"),))
    result = compare_profit_bases(agent_bridge, summary, period="2026-09")
    assert result.mark == "不可比，待核对"
    assert result.difference is None and result.difference_cents is None
    assert "2026-08" in result.explanation and "2026-09" in result.explanation


def test_q078_verified_refund_preserves_periods_and_allows_comparison(agent_bridge):
    summary = ErpProfitSummary(
        "2026-09", "USD", "530", "950",
        refund_periods=(("2026-08", "2026-09"),),
        refund_attribution_evidence="核对单 R1",
    )
    result = compare_profit_bases(agent_bridge, summary, period="2026-09")
    assert result.comparable and result.difference == 230
    assert result.to_dict()["refund_periods"] == [["2026-08", "2026-09"]]


def test_q078_mismatched_fee_total_requires_review(agent_bridge):
    summary = ErpProfitSummary("2026-09", "USD", "510", "950")
    result = compare_profit_bases(agent_bridge, summary, period="2026-09")
    assert result.difference == 210 and result.mark == "待核对"
    assert "不一致" in result.explanation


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
