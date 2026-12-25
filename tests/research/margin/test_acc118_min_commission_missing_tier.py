"""T-206 / FR-010 最低佣金与缺失尺寸档不编造费用（ACC-118）。"""

from decimal import Decimal

import pytest

from research.margin import MarginStatus, estimate_margin
from margin_support import base_request


def test_acc118_low_price_commission_uses_minimum_0_30():
    result = estimate_margin(
        **base_request(
            price="1.50",
            cost="0.50",
            shipping_fee="0",
            tax_rate="0",
            example=False,
        )
    )

    assert result.status is MarginStatus.COMPLETE
    assert Decimal("0.225") < Decimal("0.30")
    assert result.commission == Decimal("0.30")
    assert result.display_values()["佣金"] == "0.30"
    assert result.fba_fee == Decimal("3.22")
    assert result.total_fees == Decimal("3.52")
    assert result.net_profit == Decimal("-2.52")
    assert result.profit_margin_percent == Decimal("-168")
    assert result.display_values()["利润率"] == "-168.00%"


@pytest.mark.parametrize("missing_tier", ["大件超尺寸", "超大件加长"])
def test_acc118_tier_absent_from_table_reports_missing_without_fee_or_profit(
    missing_tier,
):
    result = estimate_margin(
        **base_request(
            price="10.00",
            cost="3.00",
            size_tier=missing_tier,
            example=False,
        )
    )

    assert result.status is MarginStatus.INCOMPLETE
    assert result.complete is False
    assert result.fba_fee is None
    assert result.net_profit is None
    assert result.total_fees is None
    assert result.profit_margin_percent is None
    assert "FBA 配送费" in result.missing_fields
    reasons = "；".join(result.missing_reasons)
    assert "尺寸档" in reasons
    assert missing_tier in reasons
    assert "费率表" in reasons
    # 可算项继续输出：佣金仍按 15% 复算
    assert result.commission == Decimal("1.50")
    display = result.display_values()
    assert display["佣金"] == "1.50"
    assert display["FBA 配送费"] is None
    assert display["净利润"] is None
    assert display["利润率"] is None


def test_acc118_no_fee_table_at_all_reports_missing_not_zero_fee():
    result = estimate_margin(
        **base_request(price="10.00", cost="3.00", fee_table=None, example=False)
    )

    assert result.status is MarginStatus.INCOMPLETE
    assert result.fba_fee is None
    assert result.net_profit is None
    assert result.total_fees is None
    assert result.profit_margin_percent is None
    assert result.commission == Decimal("1.50")
    assert "FBA 配送费" in result.missing_fields
    assert any("费率表" in reason for reason in result.missing_reasons)


def test_acc118_category_absent_from_table_reports_missing():
    result = estimate_margin(
        **base_request(
            price="10.00", cost="3.00", category="电子产品", example=False
        )
    )

    assert result.status is MarginStatus.INCOMPLETE
    assert result.fba_fee is None
    assert result.net_profit is None
    assert "FBA 配送费" in result.missing_fields
    assert any("电子产品" in reason for reason in result.missing_reasons)


@pytest.mark.parametrize("effective_on", ["2025-12-31", "2027-01-01"])
def test_acc118_effective_period_outside_table_reports_missing(effective_on):
    result = estimate_margin(
        **base_request(
            price="10.00", cost="3.00", effective_on=effective_on, example=False
        )
    )

    assert result.status is MarginStatus.INCOMPLETE
    assert result.fba_fee is None
    assert result.net_profit is None
    assert any(effective_on in reason for reason in result.missing_reasons)


@pytest.mark.parametrize("effective_on", ["2026-01-01", "2026-12-31"])
def test_acc118_effective_period_endpoints_are_inclusive(effective_on):
    result = estimate_margin(
        **base_request(
            price="10.00", cost="3.00", effective_on=effective_on, example=False
        )
    )

    assert result.status is MarginStatus.COMPLETE
    assert result.fba_fee == Decimal("3.22")


def test_acc118_missing_size_tier_or_category_reports_missing_fee():
    for overrides, keyword in (
        ({"size_tier": None}, "尺寸档"),
        ({"size_tier": "  "}, "尺寸档"),
        ({"category": None}, "类目"),
    ):
        result = estimate_margin(
            **base_request(price="10.00", cost="3.00", example=False, **overrides)
        )
        assert result.status is MarginStatus.INCOMPLETE
        assert result.fba_fee is None
        assert result.net_profit is None
        assert any(keyword in reason for reason in result.missing_reasons)
