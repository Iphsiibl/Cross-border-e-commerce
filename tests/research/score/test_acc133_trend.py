"""T-207 / FR-012 趋势维度原始指标计分（ACC-133）。"""

from decimal import Decimal

import pytest

from research.score import InvalidScoreInput, TrendPoint, TrendSeries, score_trend
from score_support import MONTHS_24, trend_series, trend_series_with_lists


@pytest.mark.parametrize(
    "last_mean, expected_ratio, expected_score",
    [
        ("60", "1.2", "80"),
        ("55", "1.1", "70"),
        ("50", "1", "70"),
        ("45", "0.9", "60"),
        ("44.5", "0.89", "30"),
    ],
)
def test_acc133_ratio_bands_from_means_50(
    last_mean, expected_ratio, expected_score
):
    result = score_trend(trend_series(50, last_mean))
    assert result.dimension == "trend"
    assert result.raw_value == Decimal(expected_ratio)
    assert result.score == Decimal(expected_score)
    assert result.missing_reason is None


@pytest.mark.parametrize(
    "first_mean, last_mean, expected",
    [
        ("50", "75", "100"),  # 1.50
        ("50", "65", "90"),  # 1.30
        ("50", "37.5", "30"),  # 0.75
    ],
)
def test_acc133_exact_boundary_ratios(first_mean, last_mean, expected):
    result = score_trend(trend_series(first_mean, last_mean))
    assert result.score == Decimal(expected)


@pytest.mark.parametrize(
    "last_mean, expected",
    [
        ("74.99", "90"),  # 1.4998 < 1.50，>= 1.30
        ("64.99", "80"),  # 1.2998 < 1.30，> 1.10
        ("54.99", "70"),  # 1.0998 不大于 1.10，>= 1.00
        ("49.99", "60"),  # 0.9998 < 1.00，>= 0.90
        ("44.99", "30"),  # 0.8998 < 0.90，>= 0.75
        ("37.49", "0"),  # 0.7498 < 0.75
    ],
)
def test_acc133_open_and_closed_band_edges(last_mean, expected):
    result = score_trend(trend_series(50, last_mean))
    assert result.score == Decimal(expected)


def test_acc133_uses_mean_of_first_and_last_12_months_not_single_point():
    first = [Decimal("44"), Decimal("56")] * 6  # 均值 50
    last = [Decimal("54"), Decimal("66")] * 6  # 均值 60
    result = score_trend(trend_series_with_lists(first, last))
    assert result.raw_value == Decimal("1.2")
    assert result.score == Decimal("80")
    details = dict(result.details)
    assert details["first_mean"] == Decimal("50")
    assert details["last_mean"] == Decimal("60")


def test_acc133_zero_first_mean_is_missing():
    result = score_trend(trend_series(0, 60))
    assert result.score is None
    assert result.raw_value is None
    assert "零" in result.missing_reason
    assert "前" in result.missing_reason


def test_acc133_unavailable_trend_source_is_missing():
    result = score_trend(TrendSeries.unavailable("Google Trends 不可用"))
    assert result.score is None
    assert "不可用" in result.missing_reason


def test_acc133_stable_low_confidence_fallback_is_not_valid_observation():
    points = trend_series(50, 60).points
    fallback_unavailable = TrendSeries(
        points=points,
        available=False,
        confidence="Low",
        direction="stable",
    )
    result = score_trend(fallback_unavailable)
    assert result.score is None
    assert "不可用" in result.missing_reason or "回退" in result.missing_reason

    fallback_flag = TrendSeries(
        points=points,
        fallback=True,
        confidence="Low",
        direction="stable",
    )
    result_flag = score_trend(fallback_flag)
    assert result_flag.score is None
    assert "回退" in result_flag.missing_reason or "不可用" in result_flag.missing_reason


def test_acc133_insufficient_series_is_missing():
    series = trend_series(50, 60)
    result = score_trend(TrendSeries(points=series.points[:23]))
    assert result.score is None
    assert result.missing_reason


def test_acc133_missing_value_point_is_missing():
    points = list(trend_series(50, 60).points)
    points[5] = TrendPoint(points[5].month, None)
    result = score_trend(TrendSeries(points=tuple(points)))
    assert result.score is None
    assert result.missing_reason


def test_acc133_non_contiguous_latest_24_months_is_missing():
    points = list(trend_series(50, 60).points)
    points[10] = TrendPoint("2020-01", Decimal("50"))
    result = score_trend(TrendSeries(points=tuple(points)))
    assert result.score is None
    assert result.missing_reason


def test_acc133_uses_latest_24_complete_calendar_months():
    older = tuple(
        TrendPoint(f"2023-{month:02d}", Decimal("999")) for month in range(1, 13)
    )
    recent = trend_series(50, 60).points
    result = score_trend(TrendSeries(points=older + recent))
    assert result.raw_value == Decimal("1.2")
    assert result.score == Decimal("80")
    assert dict(result.details)["months_used"] == 24


def test_acc133_none_input_is_missing():
    result = score_trend(None)
    assert result.score is None
    assert result.missing_reason


@pytest.mark.parametrize(
    "point",
    [
        TrendPoint("2024-01", 1.5),
        TrendPoint("2024-01", True),
        TrendPoint("not-a-month", Decimal("50")),
        TrendPoint("2024-01", Decimal("-1")),
        TrendPoint("2024-01", "abc"),
    ],
)
def test_acc133_invalid_trend_input_rejected(point):
    with pytest.raises(InvalidScoreInput):
        score_trend(TrendSeries(points=(point,)))


def test_acc133_duplicate_month_rejected():
    points = tuple(
        TrendPoint(MONTHS_24[0], Decimal("50")) for _ in range(24)
    )
    with pytest.raises(InvalidScoreInput):
        score_trend(TrendSeries(points=points))
