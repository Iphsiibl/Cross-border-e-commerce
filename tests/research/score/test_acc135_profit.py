"""T-207 / FR-012 利润维度原始指标计分（ACC-135）。"""

from dataclasses import replace
from decimal import Decimal

import pytest

from research.score import InvalidScoreInput, ProfitInput, score_profit
from score_support import acc135_profit


def test_acc135_margin_30_target_25_scores_80():
    result = score_profit(acc135_profit())
    assert result.dimension == "profit"
    assert result.raw_value == Decimal("5")
    assert result.score == Decimal("80")
    assert result.missing_reason is None
    details = dict(result.details)
    assert details["net_profit"] == Decimal("12")
    assert details["profit_margin_percent"] == Decimal("30")
    assert details["target_margin_percent"] == Decimal("25")
    assert details["margin_gap_points"] == Decimal("5")


@pytest.mark.parametrize(
    "delta, expected",
    [
        ("15", "100"),
        ("14.99", "90"),
        ("10", "90"),
        ("9.99", "80"),
        ("5", "80"),
        ("4.99", "70"),
        ("0", "70"),
        ("-0.01", "50"),
        ("-5", "50"),
        ("-5.01", "30"),
        ("-15", "30"),
        ("-15.01", "0"),
    ],
)
def test_acc135_each_lower_bound_and_slightly_below(delta, expected):
    target = Decimal("25")
    margin = target + Decimal(delta)
    price = Decimal("100")
    cost = price - margin
    profit = ProfitInput(
        price=price,
        product_cost=cost,
        commission=0,
        fba_fee=0,
        storage_fee=0,
        shipping_fee=0,
        tariff=0,
        target_margin_percent=target,
        currency="USD",
    )
    result = score_profit(profit)
    assert result.raw_value == Decimal(delta)
    assert result.score == Decimal(expected)
    assert result.missing_reason is None


def test_acc135_custom_target_margin_is_used():
    result = score_profit(
        replace(acc135_profit(), target_margin_percent=Decimal("30"))
    )
    assert result.raw_value == Decimal("0")
    assert result.score == Decimal("70")


def test_acc135_missing_cost_is_missing_score():
    result = score_profit(replace(acc135_profit(), product_cost=None))
    assert result.score is None
    assert result.raw_value is None
    assert "成本" in result.missing_reason


@pytest.mark.parametrize(
    "field",
    ["commission", "fba_fee", "storage_fee", "shipping_fee", "tariff"],
)
def test_acc135_missing_fee_is_missing_score(field):
    result = score_profit(replace(acc135_profit(), **{field: None}))
    assert result.score is None
    assert result.missing_reason


def test_acc135_missing_price_is_missing_score():
    result = score_profit(replace(acc135_profit(), price=None))
    assert result.score is None
    assert "售价" in result.missing_reason


def test_acc135_zero_price_is_missing_score():
    result = score_profit(replace(acc135_profit(), price=0))
    assert result.score is None
    assert "售价" in result.missing_reason
    assert "零" in result.missing_reason


def test_acc135_example_measurement_not_used_for_real_recommendation():
    result = score_profit(replace(acc135_profit(), example_only=True))
    assert result.score is None
    assert "示例测算" in result.missing_reason


def test_acc135_none_input_is_missing():
    result = score_profit(None)
    assert result.score is None
    assert result.missing_reason


@pytest.mark.parametrize(
    "overrides",
    [
        dict(price=Decimal("-1")),
        dict(product_cost=Decimal("-1")),
        dict(commission=Decimal("-0.5")),
        dict(price=40.0),
        dict(price="abc"),
        dict(target_margin_percent=Decimal("101")),
        dict(target_margin_percent=Decimal("-1")),
        dict(currency="CNY"),
        dict(currency=""),
    ],
)
def test_acc135_invalid_input_rejected(overrides):
    with pytest.raises(InvalidScoreInput):
        score_profit(replace(acc135_profit(), **overrides))
