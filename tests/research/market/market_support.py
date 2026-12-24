"""T-203 / FR-004、FR-005 测试夹具与构造器（全部为脱敏离线样例）。"""

from __future__ import annotations

from decimal import Decimal

from research.market import MarketSample, MarketSampleItem
from research.score import TrendPoint, TrendSeries

KEYWORD = "宠物饮水机"
SITE = "US"
UPDATED_AT = "2025-12-01T00:00:00Z"
MARKET_SOURCE = "Amazon 搜索结果（离线样本）"
TREND_SOURCE = "Google Trends（离线样本）"

MONTHS_24 = tuple(
    [f"2024-{month:02d}" for month in range(1, 13)]
    + [f"2025-{month:02d}" for month in range(1, 13)]
)

MONTHS_36 = tuple(
    [f"2023-{month:02d}" for month in range(1, 13)] + list(MONTHS_24)
)


def acc134_brand_sequence() -> list[str]:
    """ACC-134 品牌分布：Alpha 8、Beta 6、Gamma 4，其余 12 件各属不同品牌。"""
    brands: list[str] = []
    for index in range(8):
        brands.append((" Alpha ", "ALPHA", "alpha")[index % 3])
    for index in range(6):
        brands.append(("beta ", "BETA")[index % 2])
    brands.extend(["Gamma"] * 4)
    brands.extend(f"Solo{index}" for index in range(12))
    assert len(brands) == 30
    return brands


def market_item(
    index: int,
    *,
    asin: object = None,
    price: object = "10.00",
    rating: object = "4.6",
    review_count: object = 120,
    brand: object = "Brand",
    is_new: object = False,
) -> MarketSampleItem:
    return MarketSampleItem(
        asin=f"B{index:09d}" if asin is None else asin,
        title=f"宠物饮水机 商品 {index}",
        price=price,
        rating=rating,
        review_count=review_count,
        brand=brand,
        is_new=is_new,
    )


def acc003_items() -> list[MarketSampleItem]:
    """ACC-003：30 条商品离线样本，含完整价格、评分、评论、品牌与新品标记。

    价格 15 条 10.00、15 条 30.00 -> 均值/中位数 20、最小 10、最大 30、总体标准差 10；
    评分 15 条 4.0、15 条 5.0 -> 均值 4.5；评论数 15 条 100、15 条 300；
    品牌按 ACC-134 分布；6 件新品（占比 0.2）。
    """
    brands = acc134_brand_sequence()
    items: list[MarketSampleItem] = []
    for index in range(30):
        items.append(
            market_item(
                index,
                price="10.00" if index < 15 else "30.00",
                rating="4.0" if index < 15 else "5.0",
                review_count=100 if index < 15 else 300,
                brand=brands[index],
                is_new=index < 6,
            )
        )
    return items


def acc003_sample() -> MarketSample:
    return MarketSample(
        items=tuple(acc003_items()),
        available=True,
        source=MARKET_SOURCE,
        data_updated_at=UPDATED_AT,
    )


def acc106_items() -> list[MarketSampleItem]:
    """ACC-106：30 条样本中第 1 条价格缺失，其余 29 条价格均为 10.00。"""
    brands = acc134_brand_sequence()
    items: list[MarketSampleItem] = []
    for index in range(30):
        items.append(
            market_item(
                index,
                price=None if index == 0 else "10.00",
                brand=brands[index],
                is_new=index < 6,
            )
        )
    return items


def acc106_sample() -> MarketSample:
    return MarketSample(
        items=tuple(acc106_items()),
        available=True,
        source=MARKET_SOURCE,
        data_updated_at=UPDATED_AT,
    )


def named_items(
    brand_counts,
    *,
    start_index: int = 0,
    price: object = "10.00",
    rating: object = "4.5",
    review_count: object = 50,
    is_new: object = False,
) -> list[MarketSampleItem]:
    rows: list[MarketSampleItem] = []
    index = start_index
    for brand, count in brand_counts:
        for _ in range(count):
            rows.append(
                market_item(
                    index,
                    brand=brand,
                    price=price,
                    rating=rating,
                    review_count=review_count,
                    is_new=is_new,
                )
            )
            index += 1
    return rows


def trend_sample_24() -> TrendSeries:
    """ACC-004：2024-01 至 2025-12 的 24 个月离线趋势样本。

    前 12 个月均为 40；后 12 个月依次为
    50,50,50,50,50,50,100,95,90,50,50,50（均值 61.25，比值 1.53125，增长率 53.125%）。
    """
    first_half = [40] * 12
    second_half = [50, 50, 50, 50, 50, 50, 100, 95, 90, 50, 50, 50]
    points = tuple(
        TrendPoint(month, value)
        for month, value in zip(MONTHS_24, (*first_half, *second_half))
    )
    return TrendSeries(points=points)


def trend_with_halves(
    first_value: object, second_value: object
) -> TrendSeries:
    """构造 24 个月序列：前 12 个月同为 first_value，后 12 个月同为 second_value。"""
    points = tuple(
        TrendPoint(month, first_value) for month in MONTHS_24[:12]
    ) + tuple(TrendPoint(month, second_value) for month in MONTHS_24[12:])
    return TrendSeries(points=points)


def trend_with_values(values) -> TrendSeries:
    assert len(values) == len(MONTHS_24)
    return TrendSeries(
        points=tuple(
            TrendPoint(month, value) for month, value in zip(MONTHS_24, values)
        )
    )


def trend_36() -> TrendSeries:
    """36 个月序列：2023 全年 200、2024 全年 100、2025 全年 120。

    取 2024-01 至 2025-12 时方向 up、同比增速 20%；
    取全段 2023-01 至 2025-12 时前后半段比值 0.68 -> down，同比仍按最近 24 个月为 20%。
    """
    values = [Decimal("200")] * 12 + [Decimal("100")] * 12 + [Decimal("120")] * 12
    return TrendSeries(
        points=tuple(
            TrendPoint(month, value) for month, value in zip(MONTHS_36, values)
        )
    )
