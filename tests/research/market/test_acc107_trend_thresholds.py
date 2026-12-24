"""T-203 / FR-005 趋势方向临界值（ACC-107）。"""

from decimal import Decimal

import pytest

from market_support import KEYWORD, SITE, trend_with_halves
from research.market import analyze_trend


@pytest.mark.parametrize(
    "first_value, second_value, expected_direction",
    [
        ("100", "120", "up"),  # 比值 1.2 -> up
        ("100", "110", "stable"),  # 比值 1.1 -> stable
        ("100", "95", "stable"),  # 比值 0.95 -> stable
        ("100", "90", "stable"),  # 比值 0.9 -> stable
        ("100", "89", "down"),  # 比值 0.89 -> down
    ],
)
def test_acc107_ratio_boundaries_map_to_direction(
    first_value, second_value, expected_direction
):
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_with_halves(first_value, second_value),
        start_month="2024-01",
        end_month="2025-12",
    )
    assert result.direction == expected_direction
    assert result.available is True
    assert result.reason is None


@pytest.mark.parametrize(
    "first_value, second_value, expected_ratio, expected_direction",
    [
        ("10000", "11001", "1.1001", "up"),
        ("10000", "11000", "1.1", "stable"),
        ("10000", "9000", "0.9", "stable"),
        ("10000", "8999", "0.8999", "down"),
    ],
)
def test_acc107_just_above_below_boundaries_use_exact_comparison(
    first_value, second_value, expected_ratio, expected_direction
):
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_with_halves(first_value, second_value),
        start_month="2024-01",
        end_month="2025-12",
    )
    assert result.ratio == Decimal(expected_ratio)
    assert result.direction == expected_direction


@pytest.mark.parametrize(
    "first_value, second_value, expected_growth, expected_direction",
    [
        ("100", "120", "20", "up"),
        ("100", "110", "10", "stable"),
        ("100", "95", "-5", "stable"),
        ("100", "90", "-10", "stable"),
        ("100", "89", "-11", "down"),
    ],
)
def test_acc107_growth_rate_matches_half_mean_change(
    first_value, second_value, expected_growth, expected_direction
):
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_with_halves(first_value, second_value),
        start_month="2024-01",
        end_month="2025-12",
    )
    assert result.growth_rate == Decimal(expected_growth)
    assert result.yoy_growth == Decimal(expected_growth)
    assert result.direction == expected_direction
