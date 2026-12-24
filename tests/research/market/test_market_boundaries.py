"""T-203 / FR-004 市场概览边界、清洗、权限与并发（补充用例）。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from market_support import (
    KEYWORD,
    MARKET_SOURCE,
    SITE,
    acc003_items,
    acc003_sample,
    market_item,
    named_items,
)
from research.config import ConfigError
from research.market import (
    InvalidMarketInput,
    MarketSample,
    MarketSampleItem,
    analyze_market_overview,
)


def test_brand_concentration_requires_20_named_products_but_keeps_other_stats():
    items = named_items([(f"Brand{index}", 1) for index in range(19)])
    items.extend(
        market_item(
            100 + index,
            brand=(None, "unknown", "未知品牌")[index % 3],
        )
        for index in range(10)
    )
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))

    assert result.total_product_count == 29
    assert result.brand_count == 19
    assert result.brand_concentration is None
    assert result.brand_concentration_percent is None
    assert result.brand_concentration_sample_size == 19
    assert "20" in result.brand_concentration_reason
    assert result.confidence == "Medium"

    # 不影响其他可用统计。
    assert result.price_stats.count == 29
    assert result.price_stats.mean == Decimal("10")
    assert result.rating_stats.count == 29
    assert result.review_stats.count == 29
    assert result.new_product_ratio == Decimal("0")
    assert any("20" in note for note in result.notes)


def test_brand_concentration_available_at_20_named_products():
    items = named_items(
        [("A", 4), ("B", 4), ("C", 4)]
        + [(f"Solo{index}", 1) for index in range(8)]
    )
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert result.brand_concentration_sample_size == 20
    assert result.brand_concentration == Decimal("0.6")
    assert result.brand_concentration_reason is None
    assert [
        (share.brand, share.product_count) for share in result.top_brands
    ] == [("a", 4), ("b", 4), ("c", 4)]


def test_explicit_alias_mapping_merges_brands_and_changes_concentration():
    items = named_items(
        [("A", 4), ("B", 4), ("C", 4), ("B Inc", 1)]
        + [(f"Solo{index}", 1) for index in range(7)]
    )
    sample = MarketSample(items=items)
    before = analyze_market_overview(KEYWORD, SITE, sample)
    assert before.brand_concentration == Decimal("0.6")
    assert before.brand_count == 11

    after = analyze_market_overview(
        KEYWORD, SITE, sample, aliases={" b inc ": " B "}
    )
    assert after.brand_concentration == Decimal("0.65")
    assert after.brand_count == 10
    counts = {share.brand: share.product_count for share in after.top_brands}
    assert counts["b"] == 5


def test_unknown_brands_excluded_and_case_whitespace_merged():
    items = named_items([(" Alpha ", 5), ("ALPHA", 5), ("beta", 2)])
    items.extend(
        market_item(20 + index, brand=(None, "", "未知", "N/A")[index % 4])
        for index in range(4)
    )
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert result.brand_count == 2
    assert result.top_brands[0].brand == "alpha"
    assert result.top_brands[0].product_count == 10
    assert result.brand_concentration_sample_size == 12
    assert result.brand_concentration is None


def test_brand_concentration_only_uses_first_30_valid_results():
    first_30 = named_items(
        [("Top1", 6), ("Top2", 6), ("Top3", 6)]
        + [(f"Solo{index}", 1) for index in range(12)]
    )
    extra = named_items(
        [("Extra", 5)],
        start_index=30,
    )
    result = analyze_market_overview(
        KEYWORD, SITE, MarketSample(items=[*first_30, *extra])
    )
    assert result.total_product_count == 35
    assert result.brand_concentration == Decimal("0.6")
    assert result.brand_concentration_sample_size == 30
    # Top 品牌数量受 top_brand_limit 限制；品牌数量反映有效样本（35 件，Extra 计入）。
    assert result.brand_count == 16
    assert [
        (share.brand, share.product_count) for share in result.top_brands
    ] == [("top1", 6), ("top2", 6), ("top3", 6)]
    limited = analyze_market_overview(
        KEYWORD,
        SITE,
        MarketSample(items=[*first_30, *extra]),
        top_brand_limit=4,
    )
    assert [(share.brand, share.product_count) for share in limited.top_brands][-1] == (
        "extra",
        5,
    )


def test_duplicate_asins_do_not_inflate_brand_counts_or_cr3():
    items = acc003_items()
    duplicate = MarketSampleItem(
        asin=items[0].asin,
        title="重复 ASIN",
        price="999.00",
        rating="1.0",
        review_count=1,
        brand="alpha",
        is_new=True,
    )
    result = analyze_market_overview(
        KEYWORD, SITE, MarketSample(items=[*items, duplicate])
    )
    assert result.total_product_count == 31
    assert result.brand_concentration == Decimal("0.6")
    assert result.brand_concentration_sample_size == 30
    assert result.brand_count == 15
    assert result.top_brands[0].product_count == 8


def test_items_without_asin_are_invalid_and_counted_but_do_not_crash():
    items = acc003_items()
    items.append(market_item(99, asin="   ", price="10.00"))
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert result.total_product_count == 30
    assert result.invalid_item_count == 1
    assert result.price_stats.count == 30
    assert result.brand_concentration == Decimal("0.6")


def test_all_items_invalid_treated_as_empty_low_confidence():
    items = [market_item(index, asin=" ") for index in range(3)]
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert result.confidence == "Low"
    assert result.total_product_count == 0
    assert result.invalid_item_count == 3
    assert result.reason
    assert result.price_stats.mean is None


def test_missing_rating_and_review_count_excluded_and_flagged():
    items = [
        market_item(0, rating="4.0", review_count=10),
        market_item(1, rating=None, review_count=20),
        market_item(2, rating="5.0", review_count=""),
        market_item(3, rating="   ", review_count=None),
    ]
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert result.rating_stats.count == 2
    assert result.rating_stats.mean == Decimal("4.5")
    assert result.rating_stats.min == Decimal("4")
    assert result.rating_stats.max == Decimal("5")
    assert result.rating_stats.missing_count == 2
    assert result.review_stats.count == 2
    assert result.review_stats.total == 30
    assert result.review_stats.mean == Decimal("15")
    assert result.review_stats.median == Decimal("15")
    assert result.review_stats.min == 10
    assert result.review_stats.max == 20
    assert result.review_stats.missing_count == 2
    assert result.confidence == "Medium"


def test_all_ratings_and_reviews_missing_keep_none_not_zero():
    items = [market_item(index, rating=None, review_count=None) for index in range(4)]
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert result.rating_stats.count == 0
    assert result.rating_stats.mean is None
    assert result.rating_stats.min is None
    assert result.rating_stats.max is None
    assert result.rating_stats.missing_count == 4
    assert result.review_stats.count == 0
    assert result.review_stats.total is None
    assert result.review_stats.mean is None
    assert result.review_stats.median is None
    assert result.review_stats.min is None
    assert result.review_stats.max is None
    assert result.review_stats.missing_count == 4
    assert result.price_stats.count == 4
    assert result.confidence == "Medium"


def test_all_prices_missing_keep_price_stats_none_not_zero():
    items = [market_item(index, price=None) for index in range(3)]
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert result.price_stats.count == 0
    assert result.price_stats.mean is None
    assert result.price_stats.median is None
    assert result.price_stats.min is None
    assert result.price_stats.max is None
    assert result.price_stats.std_dev is None
    assert result.price_stats.missing_count == 3
    assert result.rating_stats.count == 3
    assert result.confidence == "Medium"


def test_new_product_flag_missing_treated_as_not_new_and_noted():
    items = [
        market_item(0, is_new=True),
        market_item(1, is_new=False),
        market_item(2, is_new=None),
        market_item(3, is_new="  "),
    ]
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert result.new_product_count == 1
    assert result.new_product_ratio == Decimal("0.25")
    assert any("新品标记缺失 2 条" in note for note in result.notes)
    assert result.confidence == "Medium"


def test_confidence_high_only_when_complete_sample():
    complete = analyze_market_overview(KEYWORD, SITE, acc003_sample())
    assert complete.confidence == "High"

    items = acc003_items()
    items[0] = MarketSampleItem(
        asin=items[0].asin,
        title=items[0].title,
        price=items[0].price,
        rating=items[0].rating,
        review_count=items[0].review_count,
        brand=items[0].brand,
        is_new=None,
    )
    partial = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert partial.confidence == "Medium"


@pytest.mark.parametrize("keyword", ["", "   ", None, 123])
def test_invalid_keyword_rejected(keyword):
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(keyword, SITE, acc003_sample())


@pytest.mark.parametrize("site", ["UK", "DE", "JP", "CA", "", 123])
def test_unsupported_site_rejected_by_config_rules(site):
    with pytest.raises(ConfigError):
        analyze_market_overview(KEYWORD, site, acc003_sample())


def test_site_case_and_whitespace_normalized():
    result = analyze_market_overview(" 宠物饮水机 ", " us ", acc003_sample())
    assert result.keyword == "宠物饮水机"
    assert result.marketplace == "US"


@pytest.mark.parametrize("sample", [[], "sample", 42, {"items": []}])
def test_sample_must_be_market_sample(sample):
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(KEYWORD, SITE, sample)


@pytest.mark.parametrize("items", [["not-an-item"], [None], "abc"])
def test_sample_items_must_be_market_sample_items(items):
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))


@pytest.mark.parametrize("bad_price", [-1, "-0.01", "abc", 12.5, True, "NaN", "Infinity"])
def test_invalid_price_rejected(bad_price):
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(
            KEYWORD, SITE, MarketSample(items=(market_item(0, price=bad_price),))
        )


@pytest.mark.parametrize("bad_rating", [-0.1, "abc", 4.5, False, "NaN"])
def test_invalid_rating_rejected(bad_rating):
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(
            KEYWORD, SITE, MarketSample(items=(market_item(0, rating=bad_rating),))
        )


@pytest.mark.parametrize("bad_review", [-1, "1.5", "abc", 1.5, True, "NaN"])
def test_invalid_review_count_rejected(bad_review):
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(
            KEYWORD,
            SITE,
            MarketSample(items=(market_item(0, review_count=bad_review),)),
        )


@pytest.mark.parametrize("bad_flag", ["yes", 1, 0, "true"])
def test_invalid_new_flag_rejected(bad_flag):
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(
            KEYWORD, SITE, MarketSample(items=(market_item(0, is_new=bad_flag),))
        )


@pytest.mark.parametrize("bad_alias", [{"": "a"}, {"a": ""}, {1: "a"}, ["a"]])
def test_invalid_aliases_rejected(bad_alias):
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(
            KEYWORD, SITE, acc003_sample(), aliases=bad_alias
        )


@pytest.mark.parametrize("limit", [0, -1, "3", 1.5, True])
def test_invalid_top_brand_limit_rejected(limit):
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(
            KEYWORD, SITE, acc003_sample(), top_brand_limit=limit
        )


def test_invalid_sample_metadata_rejected():
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(
            KEYWORD,
            SITE,
            MarketSample(items=acc003_items(), available="yes"),
        )
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(
            KEYWORD,
            SITE,
            MarketSample(items=acc003_items(), source=123),
        )
    with pytest.raises(InvalidMarketInput):
        analyze_market_overview(
            KEYWORD,
            SITE,
            MarketSample(items=acc003_items(), data_updated_at=123),
        )


def test_result_and_sample_are_immutable():
    sample = acc003_sample()
    result = analyze_market_overview(KEYWORD, SITE, sample)
    with pytest.raises(FrozenInstanceError):
        result.total_product_count = 1
    with pytest.raises(FrozenInstanceError):
        result.price_stats.mean = Decimal("1")
    with pytest.raises(FrozenInstanceError):
        sample.items[0].price = "1"
    with pytest.raises(FrozenInstanceError):
        sample.items = ()


def test_repeated_and_concurrent_market_analysis_are_deterministic():
    reference = analyze_market_overview(KEYWORD, SITE, acc003_sample())
    for _ in range(3):
        assert analyze_market_overview(KEYWORD, SITE, acc003_sample()) == reference

    def run(_: int):
        return analyze_market_overview(KEYWORD, SITE, acc003_sample())

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(40)))
    assert outcomes == [reference] * 40


def test_concurrent_available_and_unavailable_samples_do_not_share_state():
    def run(index: int):
        if index % 2:
            return analyze_market_overview(KEYWORD, SITE, acc003_sample())
        return analyze_market_overview(KEYWORD, SITE, None)

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(40)))
    for index, outcome in enumerate(outcomes):
        if index % 2:
            assert outcome.confidence == "High"
            assert outcome.total_product_count == 30
            assert outcome.price_stats.mean == Decimal("20")
        else:
            assert outcome.confidence == "Low"
            assert outcome.total_product_count == 0
            assert outcome.price_stats.mean is None
