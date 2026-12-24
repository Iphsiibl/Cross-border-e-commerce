"""T-207 / FR-012 测试夹具与构造器（全部为脱敏离线样例）。"""

from __future__ import annotations

from decimal import Decimal

from research.score import (
    CompetitorListing,
    DemandObservation,
    ProfitInput,
    SupplierQuote,
    SupplyRequirement,
    SupplySearchResult,
    TrendPoint,
    TrendSeries,
)

KEYWORD = "宠物饮水机"
SITE = "US"

MONTHS_24 = tuple(
    [f"2024-{month:02d}" for month in range(1, 13)]
    + [f"2025-{month:02d}" for month in range(1, 13)]
)


def demand_observation(
    asin: str,
    sales: object,
    *,
    site: str = SITE,
    keyword: str = KEYWORD,
    period: object = "month",
    source: str = "market",
) -> DemandObservation:
    return DemandObservation(
        asin=asin,
        estimated_monthly_sales=sales,
        period=period,
        site=site,
        keyword=keyword,
        source=source,
    )


def demand_sample(values, **kwargs) -> list[DemandObservation]:
    return [
        demand_observation(f"B{index:08d}", value, **kwargs)
        for index, value in enumerate(values)
    ]


def trend_series(first_mean: object, last_mean: object) -> TrendSeries:
    """构造最近 24 个连续完整自然月：前 12 月均值、后 12 月均值给定。"""
    points = tuple(
        TrendPoint(month, first_mean) for month in MONTHS_24[:12]
    ) + tuple(TrendPoint(month, last_mean) for month in MONTHS_24[12:])
    return TrendSeries(points=points)


def trend_series_with_lists(first_values, last_values) -> TrendSeries:
    assert len(first_values) == 12 and len(last_values) == 12
    points = tuple(
        TrendPoint(month, value)
        for month, value in zip(MONTHS_24, (*first_values, *last_values))
    )
    return TrendSeries(points=points)


def competition_listings(brand_counts, *, start_index: int = 0) -> list[CompetitorListing]:
    listings: list[CompetitorListing] = []
    index = start_index
    for brand, count in brand_counts:
        for _ in range(count):
            listings.append(
                CompetitorListing(asin=f"B{index:09d}", brand=brand)
            )
            index += 1
    return listings


def acc134_competition_listings() -> list[CompetitorListing]:
    """ACC-134：30 个不同 ASIN，前三品牌 8、6、4，其余 12 件各属不同品牌。"""
    rows: list[CompetitorListing] = []
    for index in range(8):
        brand = (" Alpha ", "ALPHA", "alpha")[index % 3]
        rows.append(CompetitorListing(asin=f"B{len(rows):09d}", brand=brand))
    for index in range(6):
        brand = ("beta ", "BETA")[index % 2]
        rows.append(CompetitorListing(asin=f"B{len(rows):09d}", brand=brand))
    for _ in range(4):
        rows.append(CompetitorListing(asin=f"B{len(rows):09d}", brand="Gamma"))
    for index in range(12):
        rows.append(CompetitorListing(asin=f"B{len(rows):09d}", brand=f"Solo{index}"))
    return rows


def competition_listings_with_top3_sum(
    top3_sum: int, *, total: int = 20
) -> list[CompetitorListing]:
    """构造 total 件具名商品，使前三品牌商品数之和恰为 top3_sum。"""
    quotient, remainder = divmod(top3_sum, 3)
    top_counts = [quotient + (1 if index < remainder else 0) for index in range(3)]
    pairs = [
        (f"Top{index}", count)
        for index, count in enumerate(top_counts)
        if count > 0
    ]
    pairs.extend((f"Solo{index}", 1) for index in range(total - top3_sum))
    return competition_listings(pairs)


def acc135_profit() -> ProfitInput:
    """ACC-135：售价 40，成本 12，佣金 6、配送 5、仓储 1、运费及关税合计 4。"""
    return ProfitInput(
        price=Decimal("40"),
        product_cost=Decimal("12"),
        commission=Decimal("6"),
        fba_fee=Decimal("5"),
        storage_fee=Decimal("1"),
        shipping_fee=Decimal("3"),
        tariff=Decimal("1"),
        target_margin_percent=Decimal("25"),
        currency="USD",
    )


REQUIREMENT = SupplyRequirement(
    product_name="宠物饮水机",
    spec="2L",
    target_price=Decimal("10"),
    quantity=100,
    target_currency="USD",
)


def valid_quote(supplier_id: str | None, **overrides) -> SupplierQuote:
    values = dict(
        supplier_id=supplier_id,
        supplier_name=None,
        product_name="宠物饮水机",
        spec="2L",
        unit_price=Decimal("8"),
        currency="USD",
        moq=50,
        min_order_amount=Decimal("500"),
        fx_rate_to_target=None,
        fx_source=None,
        fx_date=None,
        source="external",
        enabled=None,
        valid=None,
        compliant=True,
    )
    values.update(overrides)
    return SupplierQuote(**values)


def acc136_supply_result() -> SupplySearchResult:
    """ACC-136：A、B 有效，B 重复，C 过期、D 超价、E 明确不合规，仅两家计入。"""
    return SupplySearchResult(
        quotes=(
            valid_quote("A"),
            valid_quote("B"),
            valid_quote("B"),
            valid_quote("C", valid=False),
            valid_quote("D", unit_price=Decimal("12")),
            valid_quote("E", compliant=False),
        )
    )


def acc137_raw_inputs() -> dict:
    """ACC-137：合用 ACC-132～136 完整原始指标，趋势取 50 与 55。"""
    return dict(
        keyword=KEYWORD,
        site=SITE,
        demand=demand_sample([800, 1200, 1800, 2200, 5000]),
        trend=trend_series(50, 55),
        competition=acc134_competition_listings(),
        profit=acc135_profit(),
        supply_chain=acc136_supply_result(),
        supply_requirement=REQUIREMENT,
    )
