"""T-206 / FR-010 缺售价或成本请求补充、售价为零利润率留空（ACC-119）。"""

from decimal import Decimal

import pytest

from research.margin import MarginStatus, estimate_margin
from margin_support import base_request


@pytest.mark.parametrize("missing_price", [None, "", "   "])
def test_acc119_missing_price_requests_supplement_without_default_29_99(missing_price):
    result = estimate_margin(
        **base_request(price=missing_price, cost="8.50", example=False)
    )

    assert result.status is MarginStatus.NEEDS_INPUT
    assert result.price is None
    assert result.commission is None
    assert result.fba_fee is None
    assert result.total_fees is None
    assert result.net_profit is None
    assert result.profit_margin_percent is None
    assert "售价" in result.missing_fields
    assert result.supplement_request is not None
    assert "售价" in result.supplement_request
    assert "29.99" not in result.supplement_request
    assert result.example_only is False
    assert result.fee_table_version is None


@pytest.mark.parametrize("missing_cost", [None, "", "  "])
def test_acc119_missing_cost_requests_supplement_without_default_8_50(missing_cost):
    result = estimate_margin(
        **base_request(price="29.99", cost=missing_cost, example=False)
    )

    assert result.status is MarginStatus.NEEDS_INPUT
    assert result.cost is None
    assert result.commission is None
    assert result.fba_fee is None
    assert result.total_fees is None
    assert result.net_profit is None
    assert result.profit_margin_percent is None
    assert "成本" in result.missing_fields
    assert result.supplement_request is not None
    assert "成本" in result.supplement_request
    assert "8.50" not in result.supplement_request


def test_acc119_missing_both_lists_both_items():
    result = estimate_margin(
        **base_request(price=None, cost=None, example=False)
    )

    assert result.status is MarginStatus.NEEDS_INPUT
    assert set(result.missing_fields) == {"售价", "成本"}
    assert "售价" in result.supplement_request
    assert "成本" in result.supplement_request
    assert result.price is None
    assert result.cost is None
    assert result.net_profit is None


def test_acc119_missing_inputs_do_not_require_fee_table_yet():
    result = estimate_margin(price=None, cost="8.50")

    assert result.status is MarginStatus.NEEDS_INPUT
    assert "售价" in result.missing_fields
    assert result.net_profit is None


def test_acc119_example_mode_fills_missing_cost_with_labeled_assumption():
    result = estimate_margin(
        **base_request(price="29.99", cost=None, example=True)
    )

    assert result.status is MarginStatus.COMPLETE
    assert result.cost == Decimal("8.50")
    assert result.example_only is True
    assert "示例测算" in result.annotations
    assumptions = [note for note in result.annotations if "假设" in note]
    assert assumptions
    assert "8.50" in assumptions[0]
    assert result.net_profit == Decimal("13.7715")


def test_acc119_example_mode_fills_missing_price_with_labeled_assumption():
    result = estimate_margin(
        **base_request(price=None, cost="8.50", example=True)
    )

    assert result.status is MarginStatus.COMPLETE
    assert result.price == Decimal("29.99")
    assert result.example_only is True
    assumption_text = "；".join(result.annotations)
    assert "示例测算" in result.annotations
    assert "29.99" in assumption_text


def test_acc119_example_mode_with_explicit_values_is_labeled():
    result = estimate_margin(
        **base_request(price="29.99", cost="8.50", example=True)
    )
    assert result.example_only is True
    assert "示例测算" in result.annotations
    assert "佣金 15% 为估算" in result.annotations


def test_acc119_zero_price_has_empty_margin_and_denominator_reason():
    result = estimate_margin(
        **base_request(
            price="0",
            cost="8.50",
            shipping_fee="0",
            tax_rate="0",
            example=False,
        )
    )

    assert result.status is MarginStatus.COMPLETE
    assert result.price == Decimal("0")
    assert result.commission == Decimal("0.30")
    assert result.fba_fee == Decimal("3.22")
    assert result.total_fees == Decimal("3.52")
    assert result.net_profit == Decimal("-12.02")
    assert result.profit_margin_percent is None
    assert result.profit_margin_reason is not None
    assert "分母为 0" in result.profit_margin_reason
    assert "售价" in result.profit_margin_reason
    display = result.display_values()
    assert display["利润率"] is None
    assert display["净利润"] == "-12.02"
    assert result.missing_fields == ()
