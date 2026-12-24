"""T-203 / FR-004 数据源不可用与样本为空（ACC-020）。"""

import pytest

from market_support import KEYWORD, MARKET_SOURCE, SITE
from research.market import MarketSample, analyze_market_overview

EMPTY_RESULT_KEYS = (
    "keyword",
    "marketplace",
    "total_product_count",
    "price_stats",
    "rating_stats",
    "review_stats",
    "brand_count",
    "brand_concentration",
    "brand_concentration_sample_size",
    "brand_concentration_reason",
    "top_brands",
    "new_product_count",
    "new_product_ratio",
    "data_source",
    "confidence",
    "data_updated_at",
    "sample_note",
    "invalid_item_count",
    "reason",
    "notes",
)


def _assert_empty_low_confidence(result):
    assert result.keyword == KEYWORD
    assert result.marketplace == SITE
    assert result.total_product_count == 0

    price = result.price_stats
    assert price.count == 0
    assert price.mean is None
    assert price.median is None
    assert price.min is None
    assert price.max is None
    assert price.std_dev is None
    assert price.missing_count == 0

    rating = result.rating_stats
    assert rating.count == 0
    assert rating.mean is None
    assert rating.min is None
    assert rating.max is None
    assert rating.missing_count == 0

    review = result.review_stats
    assert review.count == 0
    assert review.total is None
    assert review.mean is None
    assert review.median is None
    assert review.min is None
    assert review.max is None
    assert review.missing_count == 0

    assert result.brand_count == 0
    assert result.brand_concentration is None
    assert result.brand_concentration_percent is None
    assert result.brand_concentration_sample_size == 0
    assert result.top_brands == ()
    assert result.new_product_count == 0
    assert result.new_product_ratio is None

    assert result.data_source == MARKET_SOURCE
    assert result.confidence == "Low"
    assert result.data_updated_at is None
    assert isinstance(result.sample_note, str) and result.sample_note
    assert isinstance(result.reason, str) and result.reason.strip()
    assert result.available is False
    assert result.empty is True

    data = result.to_dict()
    for key in EMPTY_RESULT_KEYS:
        assert key in data
    assert data["price_stats"]["mean"] is None
    assert data["rating_stats"]["mean"] is None
    assert data["review_stats"]["total"] is None
    assert data["brand_concentration"] is None
    assert data["top_brands"] == []
    assert data["confidence"] == "Low"


def test_acc020_data_source_unavailable_returns_complete_empty_structure():
    result = analyze_market_overview(KEYWORD, SITE, None)
    _assert_empty_low_confidence(result)
    assert "不可用" in result.reason
    assert "Traceback" not in str(result.to_dict())


def test_acc020_marked_source_unavailable_returns_complete_empty_structure():
    sample = MarketSample(available=False, reason="模拟 Amazon 服务不可用")
    result = analyze_market_overview(KEYWORD, SITE, sample)
    _assert_empty_low_confidence(result)
    assert "不可用" in result.reason
    assert "模拟 Amazon 服务不可用" in result.reason


def test_acc020_empty_sample_file_returns_complete_empty_structure():
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=()))
    _assert_empty_low_confidence(result)
    assert "为空" in result.reason


@pytest.mark.parametrize("sample", [None, MarketSample(items=()), MarketSample(available=False)])
def test_acc020_does_not_raise_or_fabricate_zero_metrics(sample):
    result = analyze_market_overview(KEYWORD, SITE, sample)
    # 不补 0：所有统计值均为 None，而不是 0。
    assert result.price_stats.mean is None
    assert result.rating_stats.mean is None
    assert result.review_stats.mean is None
    assert result.price_stats.std_dev is None
