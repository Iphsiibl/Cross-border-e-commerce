"""T-203 / FR-005 趋势分析边界、时间范围、权限与并发（补充用例）。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from market_support import (
    KEYWORD,
    MONTHS_24,
    SITE,
    TREND_SOURCE,
    trend_36,
    trend_sample_24,
    trend_with_halves,
    trend_with_values,
)
from research.config import ConfigError
from research.market import InvalidMarketInput, analyze_trend
from research.score import TrendPoint, TrendSeries


def test_q156_nonconsecutive_points_cannot_form_two_comparable_years():
    points = trend_sample_24().points
    series = TrendSeries(points=(TrendPoint("2023-11", 40), *points[1:]))
    result = analyze_trend(KEYWORD, SITE, series)
    assert len(result.trend_data) == 24
    assert result.yoy_growth is None
    assert result.confidence == "Medium"
    assert any("不连续" in note for note in result.notes)


def test_time_range_filters_points_and_uses_latest_24_for_yoy():
    series = trend_36()

    recent = analyze_trend(
        KEYWORD,
        SITE,
        series,
        start_month="2024-01",
        end_month="2025-12",
    )
    assert len(recent.trend_data) == 24
    assert recent.trend_data[0].month == "2024-01"
    assert recent.trend_data[-1].month == "2025-12"
    assert recent.direction == "up"
    assert recent.growth_rate == Decimal("20")
    assert recent.yoy_growth == Decimal("20")
    assert recent.confidence == "High"

    full = analyze_trend(
        KEYWORD,
        SITE,
        series,
        start_month="2023-01",
        end_month="2025-12",
    )
    assert len(full.trend_data) == 36
    assert full.direction == "down"
    assert full.growth_rate == Decimal("-32")
    # 同比增速按最近 24 个月（2024 vs 2025）计算，不受全段方向影响。
    assert full.yoy_growth == Decimal("20")


def test_trend_data_is_sorted_chronologically_even_if_input_unordered():
    series = trend_sample_24()
    shuffled = TrendSeries(points=tuple(reversed(series.points)))
    result = analyze_trend(
        KEYWORD,
        SITE,
        shuffled,
        start_month="2024-01",
        end_month="2025-12",
    )
    assert [point.month for point in result.trend_data] == list(MONTHS_24)
    assert result.direction == "up"
    assert result.first_half_mean == Decimal("40")


def test_range_excluding_all_points_is_unavailable():
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_sample_24(),
        start_month="2026-01",
        end_month="2026-12",
    )
    assert result.direction == "stable"
    assert result.confidence == "Low"
    assert result.growth_rate is None
    assert result.yoy_growth is None
    assert result.peak_months == ()
    assert result.reason


def test_range_with_one_point_is_insufficient():
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_sample_24(),
        start_month="2025-12",
        end_month="2025-12",
    )
    assert result.direction == "stable"
    assert result.confidence == "Low"
    assert result.growth_rate is None
    assert result.peak_months == ()


def test_two_point_series_can_compute_direction_but_not_yoy():
    series = TrendSeries(
        points=(
            TrendPoint("2024-01", "100"),
            TrendPoint("2024-02", "120"),
        )
    )
    result = analyze_trend(
        KEYWORD,
        SITE,
        series,
        start_month="2024-01",
        end_month="2024-02",
    )
    assert result.direction == "up"
    assert result.growth_rate == Decimal("20")
    assert result.yoy_growth is None
    assert result.confidence == "Medium"
    assert any("24" in note for note in result.notes)
    assert is_fallback_series_free(result)


def is_fallback_series_free(result) -> bool:
    return result.available is True and result.reason is None


def test_less_than_24_months_has_no_yoy_and_medium_confidence():
    points = tuple(TrendPoint(month, "100") for month in MONTHS_24[:12])
    result = analyze_trend(
        KEYWORD,
        SITE,
        TrendSeries(points=points),
        start_month="2024-01",
        end_month="2024-12",
    )
    assert result.direction == "stable"
    assert result.growth_rate == Decimal("0")
    assert result.yoy_growth is None
    assert result.confidence == "Medium"
    assert any("24" in note for note in result.notes)


def test_peak_months_returns_top_three_with_tie_break_earliest_first():
    first_half = [Decimal("10")] * 12
    second_half = [
        Decimal("20"),  # 2025-01
        Decimal("20"),  # 2025-02
        Decimal("30"),  # 2025-03
        Decimal("20"),  # 2025-04
        Decimal("20"),  # 2025-05
        Decimal("20"),  # 2025-06
        Decimal("20"),  # 2025-07
        Decimal("20"),  # 2025-08
        Decimal("20"),  # 2025-09
        Decimal("20"),  # 2025-10
        Decimal("20"),  # 2025-11
        Decimal("30"),  # 2025-12
    ]
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_with_values([*first_half, *second_half]),
        start_month="2024-01",
        end_month="2025-12",
    )
    assert [(peak.month, peak.value) for peak in result.peak_months] == [
        ("2025-03", Decimal("30")),
        ("2025-12", Decimal("30")),
        ("2025-01", Decimal("20")),
    ]
    assert [peak.rank for peak in result.peak_months] == [1, 2, 3]


def test_omitted_time_range_uses_series_span():
    result = analyze_trend(KEYWORD, SITE, trend_sample_24())
    assert result.start_month == "2024-01"
    assert result.end_month == "2025-12"
    assert len(result.trend_data) == 24
    assert result.direction == "up"


def test_peak_months_limited_to_available_points():
    points = (
        TrendPoint("2024-01", "100"),
        TrendPoint("2024-02", "150"),
    )
    result = analyze_trend(
        KEYWORD, SITE, TrendSeries(points=points), start_month="2024-01", end_month="2024-02"
    )
    assert [(peak.month, peak.value) for peak in result.peak_months] == [
        ("2024-02", Decimal("150")),
        ("2024-01", Decimal("100")),
    ]


@pytest.mark.parametrize("keyword", ["", "   ", None, 123])
def test_invalid_keyword_rejected(keyword):
    with pytest.raises(InvalidMarketInput):
        analyze_trend(keyword, SITE, trend_sample_24())


@pytest.mark.parametrize("site", ["UK", "DE", "JP", "CA", "", 123])
def test_unsupported_site_rejected(site):
    with pytest.raises(ConfigError):
        analyze_trend(KEYWORD, site, trend_sample_24())


@pytest.mark.parametrize("series", [[], "series", 42, {"points": []}])
def test_series_must_be_trend_series(series):
    with pytest.raises(InvalidMarketInput):
        analyze_trend(KEYWORD, SITE, series)


@pytest.mark.parametrize(
    "start_month, end_month",
    [
        ("2024-1", "2025-12"),
        ("2024-13", "2025-12"),
        ("2024-01", "2025-00"),
        ("2025-12", "2024-01"),
        ("2024-01", None),
        (None, "2025-12"),
        ("2024-01", 202512),
    ],
)
def test_invalid_time_range_rejected(start_month, end_month):
    with pytest.raises(InvalidMarketInput):
        analyze_trend(
            KEYWORD,
            SITE,
            trend_sample_24(),
            start_month=start_month,
            end_month=end_month,
        )


@pytest.mark.parametrize(
    "points",
    [
        (TrendPoint("2024-01", "10"), TrendPoint("2024-01", "20")),
        (TrendPoint("2024-01", "-1"), TrendPoint("2024-02", "20")),
        (TrendPoint("2024-01", 10.5), TrendPoint("2024-02", "20")),
        (TrendPoint("2024-01", True), TrendPoint("2024-02", "20")),
        (TrendPoint("2024-01", "NaN"), TrendPoint("2024-02", "20")),
        (TrendPoint("bad-month", "10"), TrendPoint("2024-02", "20")),
    ],
)
def test_invalid_points_rejected(points):
    with pytest.raises(InvalidMarketInput):
        analyze_trend(
            KEYWORD,
            SITE,
            TrendSeries(points=points),
            start_month=None,
            end_month=None,
        )


def test_invalid_series_metadata_rejected():
    with pytest.raises(InvalidMarketInput):
        analyze_trend(
            KEYWORD,
            SITE,
            TrendSeries(points=trend_sample_24().points, available="yes"),
        )
    with pytest.raises(InvalidMarketInput):
        analyze_trend(
            KEYWORD,
            SITE,
            TrendSeries(points=trend_sample_24().points, fallback="no"),
        )
    with pytest.raises(InvalidMarketInput):
        analyze_trend(
            KEYWORD, SITE, trend_sample_24(), data_source=123
        )
    with pytest.raises(InvalidMarketInput):
        analyze_trend(
            KEYWORD, SITE, trend_sample_24(), data_updated_at=123
        )


def test_trend_result_is_immutable():
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_sample_24(),
        start_month="2024-01",
        end_month="2025-12",
    )
    with pytest.raises(FrozenInstanceError):
        result.direction = "down"
    with pytest.raises(FrozenInstanceError):
        result.peak_months[0].value = Decimal("1")


def test_source_and_updated_at_metadata_preserved():
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_sample_24(),
        start_month="2024-01",
        end_month="2025-12",
        data_source=TREND_SOURCE,
        data_updated_at="2025-12-02T08:00:00Z",
    )
    assert result.data_source == TREND_SOURCE
    assert result.data_updated_at == "2025-12-02T08:00:00Z"


def test_repeated_and_concurrent_trend_analysis_are_deterministic():
    reference = analyze_trend(
        KEYWORD,
        SITE,
        trend_sample_24(),
        start_month="2024-01",
        end_month="2025-12",
    )
    for _ in range(3):
        assert (
            analyze_trend(
                KEYWORD,
                SITE,
                trend_sample_24(),
                start_month="2024-01",
                end_month="2025-12",
            )
            == reference
        )

    def run(_: int):
        return analyze_trend(
            KEYWORD,
            SITE,
            trend_sample_24(),
            start_month="2024-01",
            end_month="2025-12",
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(40)))
    assert outcomes == [reference] * 40


def test_concurrent_valid_and_unavailable_trend_requests_do_not_share_state():
    def run(index: int):
        if index % 2:
            return analyze_trend(
                KEYWORD,
                SITE,
                trend_sample_24(),
                start_month="2024-01",
                end_month="2025-12",
            )
        return analyze_trend(
            KEYWORD,
            SITE,
            None,
            start_month="2024-01",
            end_month="2025-12",
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(40)))
    for index, outcome in enumerate(outcomes):
        if index % 2:
            assert outcome.direction == "up"
            assert outcome.confidence == "High"
            assert outcome.available is True
        else:
            assert outcome.direction == "stable"
            assert outcome.confidence == "Low"
            assert outcome.growth_rate is None
            assert outcome.available is False


def test_down_trend_is_distinct_from_unavailable_fallback():
    down = analyze_trend(
        KEYWORD,
        SITE,
        trend_with_halves("100", "89"),
        start_month="2024-01",
        end_month="2025-12",
    )
    unavailable = analyze_trend(
        KEYWORD,
        SITE,
        None,
        start_month="2024-01",
        end_month="2025-12",
    )
    assert down.direction == "down"
    assert down.confidence != "Low"
    assert down.available is True
    assert unavailable.direction == "stable"
    assert unavailable.confidence == "Low"
    assert unavailable.available is False
