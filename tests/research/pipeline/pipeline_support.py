"""T-209 / FR-003、FR-013 九阶段调研离线样本与报告辅助（全部为脱敏样例）。

样例覆盖 ACC-002 / ACC-138 的九个阶段原始数据（ACC-137 口径）：
- 市场概览：30 条商品，品牌分布 Alpha 8、Beta 6、Gamma 4、12 个单件品牌，CR3=60%；
- 趋势：24 个完整自然月，前 12 月均值 50、后 12 月均值 55（比值 1.1，stable，趋势分 70）；
- 竞品：5 个 ASIN，BSR 缺失时按评论数 × 5 得到月销量 800/1200/1800/2200/5000（中位数 1800，需求分 90）；
- 利润：售价 40、成本 12、佣金 6、FBA 5、仓储 1、运费 3.25、关税 0.75，净利 12，利润率 30%（利润分 80）；
- 供应商：Alibaba 2 条同规格有效 USD 报价（供应链分 50）。
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from research.competition import DEFAULT_MAX_REVIEWS
from research.market import MARKET_DATA_SOURCE, MarketSample, MarketSampleItem
from research.margin import FbaFeeEntry, FbaFeeTable
from research.pipeline import MarginRequest, PipelineSample, SourcingRequest
from research.score import SupplyRequirement, TrendPoint, TrendSeries
from research.sourcing import PriceRange

KEYWORD = "宠物饮水机"
SITE = "US"
UPDATED_AT = "2025-12-01T00:00:00Z"

MONTHS_24 = tuple(
    [f"2024-{month:02d}" for month in range(1, 13)]
    + [f"2025-{month:02d}" for month in range(1, 13)]
)

DEMAND_ASINS = tuple(f"B{index:08d}" for index in range(5))

STAGE_KEYS = (
    "market_overview",
    "trend",
    "category",
    "competitors",
    "reviews",
    "keywords",
    "profit",
    "suppliers",
    "score",
)


def write_json(directory: Path, name: str, payload: object) -> Path:
    """把离线样本写到测试临时目录，返回文件路径。"""
    path = Path(directory) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def brand_sequence() -> list[str]:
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


def market_items() -> tuple[MarketSampleItem, ...]:
    brands = brand_sequence()
    rows: list[MarketSampleItem] = []
    for index in range(30):
        rows.append(
            MarketSampleItem(
                asin=f"B{index:09d}",
                title=f"宠物饮水机 商品 {index}",
                price="10.00" if index < 15 else "30.00",
                rating="4.0" if index < 15 else "5.0",
                review_count=100 if index < 15 else 300,
                brand=brands[index],
                is_new=index < 6,
            )
        )
    return tuple(rows)


def market_sample() -> MarketSample:
    return MarketSample(
        items=market_items(),
        available=True,
        source=MARKET_DATA_SOURCE,
        data_updated_at=UPDATED_AT,
    )


def unavailable_market_sample() -> MarketSample:
    return MarketSample(
        items=(),
        available=False,
        reason="Amazon 搜索离线样本不可用",
        source=MARKET_DATA_SOURCE,
        data_updated_at=None,
    )


def trend_series(first_mean: object, last_mean: object) -> TrendSeries:
    """最近 24 个连续完整自然月：前 12 月均值、后 12 月均值给定。"""
    points = tuple(
        TrendPoint(month, first_mean) for month in MONTHS_24[:12]
    ) + tuple(TrendPoint(month, last_mean) for month in MONTHS_24[12:])
    return TrendSeries(points=points)


def unavailable_trend_series() -> TrendSeries:
    return TrendSeries.unavailable("Google Trends 数据源不可用")


def competitor_payload(
    asins: tuple[str, ...] = DEMAND_ASINS,
    monthly_sales: tuple[int, ...] = (800, 1200, 1800, 2200, 5000),
    *,
    keyword: str = KEYWORD,
) -> dict:
    """构造竞品离线样本；BSR 缺失时月销量 = 评论数 × 5（离线估算参数 v1）。"""
    products: list[dict] = []
    for index, asin in enumerate(asins):
        sales = monthly_sales[index % len(monthly_sales)]
        products.append(
            {
                "asin": asin,
                "title": "宠物饮水机 智能循环过滤 静音水泵 大容量 易拆洗 离线样本",
                "price": "27.99",
                "rating": "4.5",
                "review_count": sales // 5,
                "bsr": None,
                "brand": f"Brand{index + 1}",
                "bullets": ["a", "b", "c", "d", "e"],
                "images": 7,
                "has_video": True,
                "has_a_plus": True,
                "period": "month",
            }
        )
    return {
        "version": "competitors_offline_v1",
        "site": SITE,
        "currency": "USD",
        "source": "离线样本",
        "keywords": {keyword: list(asins)},
        "products": products,
    }


def empty_competitor_payload() -> dict:
    return {
        "version": "competitors_offline_v1",
        "site": SITE,
        "currency": "USD",
        "source": "离线样本",
        "keywords": {},
        "products": [],
    }


def review_record(
    asin: str,
    index: int,
    rating: int,
    sentiment: str,
    text: str,
) -> dict:
    return {
        "review_id": f"R-{asin}-{index:03d}",
        "asin": asin,
        "rating": rating,
        "sentiment": sentiment,
        "text": text,
    }


_REVIEW_TEMPLATES = (
    (5, "positive", "出水顺畅，运行安静，容易清洗。"),
    (5, "positive", "出水顺畅，材质耐用，性价比高。"),
    (4, "positive", "运行安静，外观漂亮。"),
    (3, "neutral", "功能正常，暂时没有其他评价。"),
    (2, "negative", "用了两天就漏水，噪音大。"),
    (1, "negative", "漏水有异味，清洗困难。"),
)


def reviews_payload(asins: tuple[str, ...] = DEMAND_ASINS) -> dict:
    reviews: list[dict] = []
    for asin in asins:
        for index, (rating, sentiment, text) in enumerate(_REVIEW_TEMPLATES, start=1):
            reviews.append(review_record(asin, index, rating, sentiment, text))
    return {
        "version": "reviews_offline_v1",
        "site": SITE,
        "source": "离线样本",
        "reviews": reviews,
    }


def empty_reviews_payload() -> dict:
    return {
        "version": "reviews_offline_v1",
        "site": SITE,
        "source": "离线样本",
        "reviews": [],
    }


def suggestions_payload() -> dict:
    return {
        "version": "keyword_suggestions_offline_v1",
        "site": SITE,
        "source": "Amazon 搜索建议（离线样本）",
        "data_updated_at": UPDATED_AT,
        "available": True,
        "seeds": {
            KEYWORD: [
                {"keyword": "pet fountain", "search_volume": 60500, "suggested_cpc": "0.95"},
                {"keyword": "cat fountain", "search_volume": 49500, "suggested_cpc": "0.90"},
                {"keyword": "cat water fountain", "search_volume": 22200, "suggested_cpc": "0.72"},
                {"keyword": "pet water fountain filter", "search_volume": 14800, "suggested_cpc": "0.61"},
                {
                    "keyword": "pet water fountain stainless steel",
                    "search_volume": 6600,
                    "suggested_cpc": "0.44",
                },
            ]
        },
    }


def unavailable_suggestions_payload() -> dict:
    return {
        "version": "keyword_suggestions_offline_v1",
        "site": SITE,
        "source": "Amazon 搜索建议（离线样本）",
        "available": False,
        "seeds": {KEYWORD: []},
    }


def empty_preset_payload() -> dict:
    return {
        "version": "preset_keywords_offline_v1",
        "label": "预设扩展词",
        "seeds": {KEYWORD: []},
    }


def fee_table(fulfillment_fee: str = "5.00") -> FbaFeeTable:
    return FbaFeeTable(
        version="us-fba-2026.1",
        source="财务离线条率表示例",
        entries=(
            FbaFeeEntry(
                site="US",
                category="家居厨房",
                size_tier="小号标准",
                effective_from="2026-01-01",
                effective_to="2026-12-31",
                fulfillment_fee=fulfillment_fee,
            ),
        ),
    )


def normal_margin() -> MarginRequest:
    """ACC-137 利润口径：售价 40、成本 12，净利 12，利润率 30%（分 80）。"""
    return MarginRequest(
        price="40",
        cost="12",
        size_tier="小号标准",
        category="家居厨房",
        shipping_fee="3.25",
        tax_rate="0.0625",
        storage_fee="1",
        effective_on="2026-06-01",
        fee_table=fee_table(),
        example=False,
    )


def low_margin_24_99() -> MarginRequest:
    """ACC-104：售价 100、成本 49.10，净利 24.99，利润率 24.99%。"""
    return MarginRequest(
        price="100",
        cost="49.10",
        size_tier="小号标准",
        category="家居厨房",
        shipping_fee="0",
        tax_rate="0.1",
        storage_fee="1",
        effective_on="2026-06-01",
        fee_table=fee_table(),
        example=False,
    )


def margin_exact_25() -> MarginRequest:
    """目标边界：售价 100、成本 50，净利 25，利润率 25%（不低于目标，不终止）。"""
    return MarginRequest(
        price="100",
        cost="50",
        size_tier="小号标准",
        category="家居厨房",
        shipping_fee="4",
        tax_rate="0",
        storage_fee="1",
        effective_on="2026-06-01",
        fee_table=fee_table(),
        example=False,
    )


def missing_margin(**overrides: object) -> MarginRequest:
    values: dict[str, object] = dict(
        price=None,
        cost=None,
        size_tier="小号标准",
        category="家居厨房",
        shipping_fee="3.25",
        tax_rate="0.0625",
        storage_fee="1",
        effective_on="2026-06-01",
        fee_table=fee_table(),
        example=False,
    )
    values.update(overrides)
    return MarginRequest(**values)


def example_margin_below_target() -> MarginRequest:
    """明确选择的示例测算：售价 40、成本 30、利润率低于目标，但不得触发真实淘汰。"""
    return MarginRequest(
        price="40",
        cost="30",
        size_tier="小号标准",
        category="家居厨房",
        shipping_fee="0",
        tax_rate="0",
        storage_fee="0",
        effective_on="2026-06-01",
        fee_table=fee_table(),
        example=True,
    )


def sourcing_request(**overrides: object) -> SourcingRequest:
    values: dict[str, object] = dict(
        product_name=KEYWORD,
        price_range=PriceRange("0", "10", "USD"),
        moq=200,
        platform="Alibaba",
        requirement=SupplyRequirement(
            product_name=KEYWORD,
            spec="2L",
            target_price=Decimal("10"),
            quantity=200,
            target_currency="USD",
        ),
    )
    values.update(overrides)
    return SourcingRequest(**values)


def stage_updates(**overrides: str) -> dict[str, str]:
    values = {key: UPDATED_AT for key in STAGE_KEYS}
    values.update(overrides)
    return values


def build_sample(
    tmp_path: Path,
    *,
    trend: TrendSeries | None = None,
    margin: MarginRequest | None = None,
    sourcing: SourcingRequest | None = None,
    market: MarketSample | None = None,
    competitor_data: dict | None = None,
    review_data: dict | None = None,
    suggestions_data: dict | None = None,
    preset_data: dict | None = None,
    max_reviews: int = DEFAULT_MAX_REVIEWS,
) -> PipelineSample:
    """构造覆盖九阶段的离线样本；未覆盖项使用 ACC-002 / ACC-138 标准样例。"""
    asins = DEMAND_ASINS
    if competitor_data is not None:
        keywords = competitor_data.get("keywords", {})
        raw_asins = keywords.get(KEYWORD, []) if isinstance(keywords, dict) else []
        asins = tuple(raw_asins) if raw_asins else DEMAND_ASINS

    competitor_path = write_json(
        tmp_path,
        "competitors.json",
        competitor_data if competitor_data is not None else competitor_payload(),
    )
    reviews_path = write_json(
        tmp_path,
        "reviews.json",
        review_data if review_data is not None else reviews_payload(asins),
    )
    suggestions_path = write_json(
        tmp_path,
        "suggestions.json",
        suggestions_data if suggestions_data is not None else suggestions_payload(),
    )
    preset_path = None
    if preset_data is not None:
        preset_path = write_json(tmp_path, "preset.json", preset_data)

    return PipelineSample(
        market=market if market is not None else market_sample(),
        trend=trend if trend is not None else trend_series(50, 55),
        trend_start_month="2024-01",
        trend_end_month="2025-12",
        trend_data_updated_at=UPDATED_AT,
        competitor_path=competitor_path,
        max_reviews=max_reviews,
        reviews_path=reviews_path,
        max_keywords=20,
        suggestions_path=suggestions_path,
        preset_path=preset_path,
        margin=margin if margin is not None else normal_margin(),
        sourcing=sourcing if sourcing is not None else sourcing_request(),
        stage_updated_at=stage_updates(),
    )


def report_section(report: str, heading: str) -> str:
    """取 Markdown 报告中某个 ``## 标题`` 到下一个 ``## 标题`` 之间的内容。"""
    marker = f"## {heading}"
    start = report.find(marker)
    assert start >= 0, f"报告缺少章节：{heading}"
    start += len(marker)
    end = report.find("\n## ", start)
    if end < 0:
        end = len(report)
    return report[start:end]


def table_rows(section: str) -> list[list[str]]:
    """解析章节中结论表格的数据行（跳过表头与分隔行）。"""
    lines = [line.strip() for line in section.splitlines() if line.strip().startswith("|")]
    rows: list[list[str]] = []
    for line in lines:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if not cells:
            continue
        if cells[0] == "结论" or set("".join(cells)) <= {"-", " ", ":", "|"}:
            continue
        rows.append(cells)
    return rows
