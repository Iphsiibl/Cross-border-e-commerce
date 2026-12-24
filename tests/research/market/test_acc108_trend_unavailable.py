"""T-203 / FR-005 趋势数据源不可用与空序列（ACC-108）。"""

from decimal import Decimal

import pytest

from market_support import KEYWORD, SITE, TREND_SOURCE, trend_with_halves, trend_with_values
from research.market import analyze_trend
from research.score import TrendPoint, TrendSeries


def _assert_fallback(result):
    assert result.direction == "stable"
    assert result.direction != "down"
    assert result.confidence == "Low"
    assert isinstance(result.reason, str) and result.reason.strip()
    assert result.growth_rate is None
    assert result.yoy_growth is None
    assert result.peak_months == ()
    assert result.available is False
    assert result.first_half_mean is None
    assert result.second_half_mean is None
    assert result.ratio is None
    data = result.to_dict()
    assert data["direction"] == "stable"
    assert data["confidence"] == "Low"
    assert data["growth_rate"] is None
    assert data["yoy_growth"] is None
    assert data["peak_months"] == []
    assert data["reason"]


def test_acc108_source_unavailable_missing_series():
    result = analyze_trend(
        KEYWORD,
        SITE,
        None,
        start_month="2024-01",
        end_month="2025-12",
    )
    _assert_fallback(result)
    assert "不可用" in result.reason
    assert result.trend_data == ()
    assert result.data_source == TREND_SOURCE


def test_acc108_source_marked_unavailable():
    series = TrendSeries.unavailable("模拟 Google Trends 不可用")
    result = analyze_trend(
        KEYWORD,
        SITE,
        series,
        start_month="2024-01",
        end_month="2025-12",
    )
    _assert_fallback(result)
    assert "模拟 Google Trends 不可用" in result.reason
    assert "不可用" in result.reason


def test_acc108_empty_series():
    result = analyze_trend(
        KEYWORD,
        SITE,
        TrendSeries(points=()),
        start_month="2024-01",
        end_month="2025-12",
    )
    _assert_fallback(result)
    assert result.trend_data == ()


def test_acc108_series_with_only_one_point_is_insufficient():
    result = analyze_trend(
        KEYWORD,
        SITE,
        TrendSeries(points=(TrendPoint("2024-01", "50"),)),
        start_month="2024-01",
        end_month="2025-12",
    )
    _assert_fallback(result)
    assert "不足" in result.reason or "不足" in result.description


def test_acc108_missing_value_in_series_is_unavailable():
    values = [Decimal("50")] * 23 + [None]
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_with_values(values),
        start_month="2024-01",
        end_month="2025-12",
    )
    _assert_fallback(result)
    assert "缺失" in result.reason


def test_acc108_zero_first_half_mean_is_unavailable_not_down():
    values = [Decimal("0")] * 12 + [Decimal("20")] * 12
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_with_values(values),
        start_month="2024-01",
        end_month="2025-12",
    )
    _assert_fallback(result)
    assert "前半段" in result.reason or "零" in result.reason


def test_acc108_stable_low_fallback_input_is_not_misjudged_as_down():
    series = TrendSeries(
        points=trend_with_halves("100", "80").points,
        available=True,
        confidence="Low",
        direction="stable",
        fallback=True,
    )
    result = analyze_trend(
        KEYWORD,
        SITE,
        series,
        start_month="2024-01",
        end_month="2025-12",
    )
    _assert_fallback(result)


@pytest.mark.parametrize(
    "series",
    [None, TrendSeries(points=()), TrendSeries.unavailable("断源")],
)
def test_acc108_never_reports_down_when_source_unavailable(series):
    result = analyze_trend(
        KEYWORD,
        SITE,
        series,
        start_month="2024-01",
        end_month="2025-12",
    )
    assert result.direction == "stable"
    assert result.confidence == "Low"
