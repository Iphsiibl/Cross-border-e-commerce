"""T-203 / FR-004 价格缺失（ACC-106）。"""

from decimal import Decimal

from market_support import KEYWORD, SITE, acc106_items, acc106_sample
from research.market import MarketSample, analyze_market_overview


def test_acc106_one_missing_price_computes_price_stats_over_remaining_29():
    result = analyze_market_overview(KEYWORD, SITE, acc106_sample())

    assert result.total_product_count == 30
    price = result.price_stats
    assert price.count == 29
    assert price.missing_count == 1
    assert price.mean == Decimal("10")
    assert price.median == Decimal("10")
    assert price.min == Decimal("10")
    assert price.max == Decimal("10")
    assert price.std_dev == Decimal("0")

    # 缺失 1 条价格有明示说明。
    assert any("缺失 1 条" in note and "29" in note for note in result.notes)

    # 其他统计不受影响。
    assert result.rating_stats.count == 30
    assert result.review_stats.count == 30
    assert result.brand_concentration == Decimal("0.6")
    assert result.new_product_count == 6
    assert result.new_product_ratio == Decimal("0.2")


def test_acc106_missing_price_not_counted_as_zero():
    items = acc106_items()
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    # 若把缺失价格按 0 处理，均值会变成 290/30≈9.67、最小值为 0。
    assert result.price_stats.mean == Decimal("10")
    assert result.price_stats.min == Decimal("10")
    assert result.price_stats.mean != Decimal(290) / Decimal(30)


def test_acc106_blank_price_string_is_also_missing():
    items = list(acc106_items())
    items[0] = type(items[0])(
        asin=items[0].asin,
        title=items[0].title,
        price="   ",
        rating=items[0].rating,
        review_count=items[0].review_count,
        brand=items[0].brand,
        is_new=items[0].is_new,
    )
    result = analyze_market_overview(KEYWORD, SITE, MarketSample(items=items))
    assert result.price_stats.count == 29
    assert result.price_stats.missing_count == 1
    assert result.price_stats.min == Decimal("10")
