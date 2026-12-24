"""T-203 / FR-004 市场概览（ACC-003）。"""

from decimal import Decimal

from market_support import (
    KEYWORD,
    MARKET_SOURCE,
    SITE,
    UPDATED_AT,
    acc003_sample,
    acc134_brand_sequence,
)
from research.market import MarketSample, MarketSampleItem, analyze_market_overview


def test_acc003_30_item_sample_returns_full_market_overview():
    result = analyze_market_overview(KEYWORD, SITE, acc003_sample())

    assert result.keyword == KEYWORD
    assert result.marketplace == SITE
    assert result.total_product_count == 30

    price = result.price_stats
    assert price.count == 30
    assert price.mean == Decimal("20")
    assert price.median == Decimal("20")
    assert price.min == Decimal("10")
    assert price.max == Decimal("30")
    assert price.std_dev == Decimal("10")
    assert price.missing_count == 0

    rating = result.rating_stats
    assert rating.count == 30
    assert rating.mean == Decimal("4.5")
    assert rating.min == Decimal("4")
    assert rating.max == Decimal("5")
    assert rating.missing_count == 0

    review = result.review_stats
    assert review.count == 30
    assert review.total == 6000
    assert review.mean == Decimal("200")
    assert review.median == Decimal("200")
    assert review.min == 100
    assert review.max == 300
    assert review.missing_count == 0

    assert result.brand_count == 15
    assert result.brand_concentration == Decimal("0.6")
    assert result.brand_concentration_percent == Decimal("60")
    assert result.brand_concentration_sample_size == 30
    assert result.brand_concentration_reason is None
    assert [
        (share.brand, share.product_count) for share in result.top_brands
    ] == [("alpha", 8), ("beta", 6), ("gamma", 4)]

    assert result.new_product_count == 6
    assert result.new_product_ratio == Decimal("0.2")

    assert result.data_source == MARKET_SOURCE
    assert result.confidence == "High"
    assert result.data_updated_at == UPDATED_AT
    assert "前 30 个产品" in result.sample_note
    assert "不完整" in result.sample_note
    assert result.reason is None
    assert result.invalid_item_count == 0
    assert result.available is True
    assert result.empty is False


def test_acc003_brand_concentration_uses_acc134_distribution_60_percent():
    items = [
        MarketSampleItem(
            asin=f"B{index:09d}",
            price="10.00",
            rating="4.5",
            review_count=10,
            brand=brand,
            is_new=False,
        )
        for index, brand in enumerate(acc134_brand_sequence())
    ]
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))

    assert result.brand_concentration == Decimal("0.6")
    assert result.brand_concentration_percent == Decimal("60")
    assert result.brand_concentration_sample_size == 30
    assert result.top_brands[0].brand == "alpha"
    assert result.top_brands[0].product_count == 8


def test_acc003_output_serializes_all_required_fields_to_dict():
    result = analyze_market_overview(KEYWORD, SITE, acc003_sample())
    data = result.to_dict()

    for key in (
        "keyword",
        "marketplace",
        "total_product_count",
        "price_stats",
        "rating_stats",
        "review_stats",
        "brand_count",
        "brand_concentration",
        "brand_concentration_sample_size",
        "top_brands",
        "new_product_count",
        "new_product_ratio",
        "data_source",
        "confidence",
        "data_updated_at",
        "sample_note",
        "reason",
        "notes",
    ):
        assert key in data

    assert data["total_product_count"] == 30
    assert data["price_stats"]["mean"] == "20"
    assert data["price_stats"]["median"] == "20"
    assert data["price_stats"]["min"] == "10"
    assert data["price_stats"]["max"] == "30"
    assert data["price_stats"]["std_dev"] == "10"
    assert data["brand_concentration"] == "0.6"
    assert data["brand_concentration_percent"] == "60"
    assert data["new_product_ratio"] == "0.2"
    assert data["confidence"] == "High"
    assert data["top_brands"][0] == {
        "rank": 1,
        "brand": "alpha",
        "product_count": 8,
    }
    assert "前 30 个产品" in data["sample_note"]
