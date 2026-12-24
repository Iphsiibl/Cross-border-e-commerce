"""T-203 / FR-005 趋势分析离线样本（ACC-004）。"""

from decimal import Decimal

from market_support import (
    KEYWORD,
    MONTHS_24,
    SITE,
    TREND_SOURCE,
    UPDATED_AT,
    trend_sample_24,
)
from research.market import analyze_trend


def test_acc004_24_month_offline_sample_returns_trend_fields():
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_sample_24(),
        start_month="2024-01",
        end_month="2025-12",
        data_source=TREND_SOURCE,
        data_updated_at=UPDATED_AT,
    )

    assert result.keyword == KEYWORD
    assert result.marketplace == SITE
    assert result.start_month == "2024-01"
    assert result.end_month == "2025-12"
    assert result.direction == "up"
    assert result.growth_rate == Decimal("53.125")
    assert result.yoy_growth == Decimal("53.125")
    assert result.confidence == "High"
    assert result.data_source == TREND_SOURCE
    assert result.data_updated_at == UPDATED_AT
    assert result.available is True
    assert result.reason is None

    assert [
        (peak.rank, peak.month, peak.value) for peak in result.peak_months
    ] == [
        (1, "2025-07", Decimal("100")),
        (2, "2025-08", Decimal("95")),
        (3, "2025-09", Decimal("90")),
    ]

    assert [point.month for point in result.trend_data] == list(MONTHS_24)
    assert len(result.trend_data) == 24
    assert result.trend_data[0].value == Decimal("40")
    assert result.trend_data[6].value == Decimal("40")
    assert result.trend_data[12].value == Decimal("50")
    assert result.trend_data[18].value == Decimal("100")
    assert result.trend_data[-1].value == Decimal("50")

    assert result.first_half_mean == Decimal("40")
    assert result.second_half_mean == Decimal("61.25")
    assert result.ratio == Decimal("1.53125")


def test_acc004_to_dict_contains_required_output_fields():
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_sample_24(),
        start_month="2024-01",
        end_month="2025-12",
    )
    data = result.to_dict()
    for key in (
        "keyword",
        "marketplace",
        "direction",
        "growth_rate",
        "yoy_growth",
        "peak_months",
        "trend_data",
        "data_source",
        "confidence",
        "data_updated_at",
        "start_month",
        "end_month",
        "available",
        "reason",
        "description",
        "notes",
    ):
        assert key in data
    assert data["direction"] == "up"
    assert data["growth_rate"] == "53.125"
    assert data["yoy_growth"] == "53.125"
    assert data["peak_months"][0] == {
        "rank": 1,
        "month": "2025-07",
        "value": "100",
    }
    assert len(data["trend_data"]) == 24
    assert data["trend_data"][0] == {"month": "2024-01", "value": "40"}
    assert data["confidence"] == "High"


def test_acc004_description_is_factual_without_causal_overreach():
    result = analyze_trend(
        KEYWORD,
        SITE,
        trend_sample_24(),
        start_month="2024-01",
        end_month="2025-12",
    )
    for forbidden in ("因为", "由于", "导致", "预计", "必将", "说明市场", "将会"):
        assert forbidden not in result.description
    assert "up" in result.description
    assert "2025-07" in result.description
