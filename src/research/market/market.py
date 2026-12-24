"""T-203 / FR-004 市场概览：离线复算容量、价格带、评分、评论、品牌与新品。

规则：
- 输入品类关键词、目标站点与获批离线样本（Q-016），不在线抓取；
- 样本仅反映前 N 个产品，输出标注可能不完整（S-001 §8.1.4 L857）；
- 缺失字段逐项跳过并标注缺失条数，不补 0（ACC-106）；
- 数据源不可用与样本为空均返回字段齐全的空统计结构、Low 置信度与原因
  （ACC-020、S-001 §11.1）；
- 品牌集中度复用 FR-012 的 CR3 清洗与计算（前 30 个有效结果按 ASIN
  去重、品牌去首尾空白并统一大小写、仅显式别名合并、排除未知品牌、
  具名商品至少 20 件），样本不足只影响该指标并说明原因（ACC-003）；
- 品牌数量与 Top 品牌采用同一清洗口径但覆盖全部有效样本（按 ASIN
  去重、排除未知品牌），Top 品牌按商品数降序、同数按品牌名升序；
- 价格标准差按总体标准差（除以 N）计算；评分/评论数分布以数量、均值、
  最值与中位数等统计量呈现，不自行分桶。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from finance.precision import fraction_decimal
from research.config import validate_site
from research.score import (
    CompetitorListing,
    InvalidScoreInput,
    score_competition,
)

from ._values import (
    is_missing,
    optional_text,
    parse_decimal,
    parse_non_negative_integer,
    require_text,
    sqrt_fraction,
)
from .models import (
    BrandShare,
    Confidence,
    InvalidMarketInput,
    MARKET_DATA_SOURCE,
    MARKET_SAMPLE_SCOPE_NOTE,
    MarketOverviewResult,
    MarketSample,
    MarketSampleItem,
    PriceStats,
    RatingStats,
    ReviewStats,
)

_ZERO = Decimal("0")

_UNKNOWN_BRANDS = frozenset(
    {"", "unknown", "未知", "未知品牌", "无品牌", "none", "n/a", "na"}
)


def _decimal(value: Fraction) -> Decimal:
    return fraction_decimal(value)


def _normalize_aliases(aliases: Mapping[str, str] | None) -> dict[str, str]:
    if aliases is None:
        return {}
    if not isinstance(aliases, Mapping):
        raise InvalidMarketInput("品牌别名映射无效：须为映射")
    result: dict[str, str] = {}
    for key, value in aliases.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise InvalidMarketInput("品牌别名映射无效：键和值须为文本")
        normalized_key = key.strip().casefold()
        normalized_value = value.strip().casefold()
        if not normalized_key or not normalized_value:
            raise InvalidMarketInput("品牌别名映射无效：键和值不能为空")
        result[normalized_key] = normalized_value
    return result


def _normalize_brand(value: object, aliases: Mapping[str, str]) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidMarketInput("品牌无效：须为文本或 None")
    normalized = value.strip().casefold()
    if normalized in _UNKNOWN_BRANDS:
        return None
    canonical = aliases.get(normalized, normalized)
    if canonical in _UNKNOWN_BRANDS:
        return None
    return canonical


def _empty_stats() -> tuple[PriceStats, RatingStats, ReviewStats]:
    return (
        PriceStats(
            count=0,
            mean=None,
            median=None,
            min=None,
            max=None,
            std_dev=None,
            missing_count=0,
        ),
        RatingStats(count=0, mean=None, min=None, max=None, missing_count=0),
        ReviewStats(
            count=0,
            total=None,
            mean=None,
            median=None,
            min=None,
            max=None,
            missing_count=0,
        ),
    )


def _empty_overview(
    *,
    keyword: str,
    marketplace: str,
    data_source: str,
    data_updated_at: str | None,
    invalid_item_count: int,
    reason: str,
    sample_note: str,
) -> MarketOverviewResult:
    price_stats, rating_stats, review_stats = _empty_stats()
    return MarketOverviewResult(
        keyword=keyword,
        marketplace=marketplace,
        total_product_count=0,
        price_stats=price_stats,
        rating_stats=rating_stats,
        review_stats=review_stats,
        brand_count=0,
        brand_concentration=None,
        brand_concentration_sample_size=0,
        brand_concentration_reason=None,
        top_brands=(),
        new_product_count=0,
        new_product_ratio=None,
        data_source=data_source,
        confidence=Confidence.LOW,
        data_updated_at=data_updated_at,
        sample_note=sample_note,
        invalid_item_count=invalid_item_count,
        reason=reason,
        notes=(reason,),
    )


def _price_stats(prices: list[Decimal], missing: int) -> PriceStats:
    if not prices:
        return PriceStats(
            count=0,
            mean=None,
            median=None,
            min=None,
            max=None,
            std_dev=None,
            missing_count=missing,
        )
    fractions = [Fraction(value) for value in prices]
    count = len(fractions)
    mean = sum(fractions, Fraction(0)) / count
    ordered = sorted(prices)
    if count % 2:
        median = Fraction(ordered[count // 2])
    else:
        median = (
            Fraction(ordered[count // 2 - 1]) + Fraction(ordered[count // 2])
        ) / 2
    variance = (
        sum(((value - mean) ** 2 for value in fractions), Fraction(0)) / count
    )
    return PriceStats(
        count=count,
        mean=_decimal(mean),
        median=_decimal(median),
        min=_decimal(Fraction(ordered[0])),
        max=_decimal(Fraction(ordered[-1])),
        std_dev=sqrt_fraction(variance),
        missing_count=missing,
    )


def _rating_stats(ratings: list[Decimal], missing: int) -> RatingStats:
    if not ratings:
        return RatingStats(
            count=0,
            mean=None,
            min=None,
            max=None,
            missing_count=missing,
        )
    fractions = [Fraction(value) for value in ratings]
    count = len(fractions)
    mean = sum(fractions, Fraction(0)) / count
    return RatingStats(
        count=count,
        mean=_decimal(mean),
        min=_decimal(min(fractions)),
        max=_decimal(max(fractions)),
        missing_count=missing,
    )


def _review_stats(reviews: list[int], missing: int) -> ReviewStats:
    if not reviews:
        return ReviewStats(
            count=0,
            total=None,
            mean=None,
            median=None,
            min=None,
            max=None,
            missing_count=missing,
        )
    count = len(reviews)
    ordered = sorted(reviews)
    total = sum(ordered)
    if count % 2:
        median_fraction = Fraction(ordered[count // 2])
    else:
        median_fraction = Fraction(
            ordered[count // 2 - 1] + ordered[count // 2], 2
        )
    return ReviewStats(
        count=count,
        total=total,
        mean=_decimal(Fraction(total, count)),
        median=_decimal(median_fraction),
        min=ordered[0],
        max=ordered[-1],
        missing_count=missing,
    )


def _brand_distribution(
    items: list[MarketSampleItem], aliases: Mapping[str, str]
) -> dict[str, int]:
    """基于有效样本（按 ASIN 去重、排除未知品牌）统计品牌商品数。"""
    seen_asins: set[str] = set()
    counts: dict[str, int] = {}
    for item in items:
        asin_key = item.asin.strip().casefold()
        if asin_key in seen_asins:
            continue
        seen_asins.add(asin_key)
        brand = _normalize_brand(item.brand, aliases)
        if brand is None:
            continue
        counts[brand] = counts.get(brand, 0) + 1
    return counts


@dataclass(frozen=True)
class _ParsedItems:
    valid_items: list[MarketSampleItem]
    prices: list[Decimal]
    ratings: list[Decimal]
    reviews: list[int]
    missing_prices: int
    missing_ratings: int
    missing_reviews: int
    missing_new_flags: int
    new_count: int
    invalid_items: int


def _parse_items(items: Iterable[object]) -> _ParsedItems:
    valid_items: list[MarketSampleItem] = []
    prices: list[Decimal] = []
    ratings: list[Decimal] = []
    reviews: list[int] = []
    missing_prices = 0
    missing_ratings = 0
    missing_reviews = 0
    missing_new_flags = 0
    new_count = 0
    invalid_items = 0

    for item in items:
        if not isinstance(item, MarketSampleItem):
            raise InvalidMarketInput("市场样本无效：商品项须为 MarketSampleItem")
        if item.asin is not None and not isinstance(item.asin, str):
            raise InvalidMarketInput("ASIN 无效：须为文本或 None")
        if is_missing(item.asin):
            invalid_items += 1
            continue
        asin_text = item.asin.strip()
        if not asin_text:
            invalid_items += 1
            continue
        optional_text(item.title, "商品标题")
        if item.brand is not None and not isinstance(item.brand, str):
            raise InvalidMarketInput("品牌无效：须为文本或 None")
        if is_missing(item.price):
            missing_prices += 1
        else:
            price = parse_decimal(item.price, "价格")
            if price < _ZERO:
                raise InvalidMarketInput("价格无效：不能为负")
            prices.append(price)
        if is_missing(item.rating):
            missing_ratings += 1
        else:
            rating = parse_decimal(item.rating, "评分")
            if rating < _ZERO:
                raise InvalidMarketInput("评分无效：不能为负")
            ratings.append(rating)
        if is_missing(item.review_count):
            missing_reviews += 1
        else:
            reviews.append(
                parse_non_negative_integer(item.review_count, "评论数")
            )
        if is_missing(item.is_new):
            missing_new_flags += 1
        elif isinstance(item.is_new, bool):
            if item.is_new:
                new_count += 1
        else:
            raise InvalidMarketInput("新品标记无效：须为布尔值")

        valid_items.append(item)

    return _ParsedItems(
        valid_items=valid_items,
        prices=prices,
        ratings=ratings,
        reviews=reviews,
        missing_prices=missing_prices,
        missing_ratings=missing_ratings,
        missing_reviews=missing_reviews,
        missing_new_flags=missing_new_flags,
        new_count=new_count,
        invalid_items=invalid_items,
    )


def analyze_market_overview(
    keyword: object,
    marketplace: object = "US",
    sample: MarketSample | None = None,
    *,
    aliases: Mapping[str, str] | None = None,
    top_brand_limit: int = 3,
) -> MarketOverviewResult:
    """计算市场概览指标（FR-004）。

    数据源不可用（sample 为 None 或 available=False）与样本为空均返回
    字段齐全的空统计结构、confidence=Low 与原因说明，不抛异常；非法输入
    则抛 ``InvalidMarketInput``，不受支持的站点由 FR-018 的 ``ConfigError``
    拒绝。
    """
    keyword_text = require_text(keyword, "关键词")
    marketplace_text = validate_site(marketplace, item="站点")
    if (
        isinstance(top_brand_limit, bool)
        or not isinstance(top_brand_limit, int)
        or top_brand_limit < 1
    ):
        raise InvalidMarketInput("Top 品牌数量无效：须为不小于 1 的整数")
    alias_map = _normalize_aliases(aliases)

    if sample is None:
        return _empty_overview(
            keyword=keyword_text,
            marketplace=marketplace_text,
            data_source=MARKET_DATA_SOURCE,
            data_updated_at=None,
            invalid_item_count=0,
            reason="Amazon 搜索数据源不可用，未提供离线样本",
            sample_note="无可用样本：数据源不可用，未形成有效样本范围",
        )
    if not isinstance(sample, MarketSample):
        raise InvalidMarketInput("市场样本无效：须为 MarketSample 或 None")
    if not isinstance(sample.available, bool):
        raise InvalidMarketInput("市场样本无效：available 须为布尔值")
    if isinstance(sample.items, (str, bytes, bytearray)) or not isinstance(
        sample.items, Iterable
    ):
        raise InvalidMarketInput("市场样本无效：items 须为商品项序列")
    source_text = (
        optional_text(sample.source, "数据来源") or MARKET_DATA_SOURCE
    )
    updated_at = optional_text(sample.data_updated_at, "数据更新时间")
    sample_reason = optional_text(sample.reason, "不可用原因")

    if sample.available is False:
        reason = (
            f"Amazon 搜索数据源不可用：{sample_reason}"
            if sample_reason
            else "Amazon 搜索数据源不可用"
        )
        return _empty_overview(
            keyword=keyword_text,
            marketplace=marketplace_text,
            data_source=source_text,
            data_updated_at=updated_at,
            invalid_item_count=0,
            reason=reason,
            sample_note="无可用样本：数据源不可用，未形成有效样本范围",
        )

    parsed = _parse_items(sample.items)
    if not parsed.valid_items:
        if parsed.invalid_items:
            reason = "样本无有效商品（缺少 ASIN），按无数据处理"
        else:
            reason = "样本为空：未包含任何商品数据，无法计算市场概览"
        return _empty_overview(
            keyword=keyword_text,
            marketplace=marketplace_text,
            data_source=source_text,
            data_updated_at=updated_at,
            invalid_item_count=parsed.invalid_items,
            reason=reason,
            sample_note="无可用样本：样本为空或缺少有效商品，未形成有效样本范围",
        )

    total = len(parsed.valid_items)
    price_stats = _price_stats(parsed.prices, parsed.missing_prices)
    rating_stats = _rating_stats(parsed.ratings, parsed.missing_ratings)
    review_stats = _review_stats(parsed.reviews, parsed.missing_reviews)

    # 品牌集中度按 FR-012 的 CR3 清洗与计算，复用已验收的竞争维度逻辑。
    try:
        competition = score_competition(
            [
                CompetitorListing(asin=item.asin, brand=item.brand)
                for item in parsed.valid_items
            ],
            aliases=aliases,
        )
    except InvalidScoreInput as exc:
        raise InvalidMarketInput(str(exc)) from exc

    competition_details = dict(competition.details)
    brand_concentration = (
        competition.raw_value if competition.available else None
    )
    brand_concentration_sample_size = int(
        competition_details.get("named_products", 0)
    )
    brand_concentration_reason = competition.missing_reason

    brand_counts = _brand_distribution(parsed.valid_items, alias_map)
    brand_count = len(brand_counts)
    ordered_brands = sorted(
        brand_counts.items(), key=lambda entry: (-entry[1], entry[0])
    )
    top_brands = tuple(
        BrandShare(rank=rank, brand=brand, product_count=count)
        for rank, (brand, count) in enumerate(
            ordered_brands[:top_brand_limit], start=1
        )
    )

    new_ratio = _decimal(Fraction(parsed.new_count, total))
    notes: list[str] = []
    if parsed.missing_prices:
        if price_stats.count:
            notes.append(
                f"价格缺失 {parsed.missing_prices} 条，价格统计基于其余 "
                f"{price_stats.count} 条计算"
            )
        else:
            notes.append(
                f"价格缺失 {parsed.missing_prices} 条，无有效价格，价格统计留空"
            )
    if parsed.missing_ratings:
        if rating_stats.count:
            notes.append(
                f"评分缺失 {parsed.missing_ratings} 条，评分统计基于其余 "
                f"{rating_stats.count} 条计算"
            )
        else:
            notes.append(
                f"评分缺失 {parsed.missing_ratings} 条，无有效评分，评分统计留空"
            )
    if parsed.missing_reviews:
        if review_stats.count:
            notes.append(
                f"评论数缺失 {parsed.missing_reviews} 条，评论数统计基于其余 "
                f"{review_stats.count} 条计算"
            )
        else:
            notes.append(
                f"评论数缺失 {parsed.missing_reviews} 条，无有效评论数，评论数统计留空"
            )
    if parsed.missing_new_flags:
        notes.append(
            f"新品标记缺失 {parsed.missing_new_flags} 条，未计入新品"
        )
    if parsed.invalid_items:
        notes.append(f"无效结果 {parsed.invalid_items} 条（缺少 ASIN）已忽略")
    if brand_concentration_reason:
        notes.append(brand_concentration_reason)

    partial = (
        parsed.missing_prices > 0
        or parsed.missing_ratings > 0
        or parsed.missing_reviews > 0
        or parsed.missing_new_flags > 0
        or brand_concentration is None
    )
    confidence = Confidence.MEDIUM if partial else Confidence.HIGH
    sample_note = (
        f"样本为前 {total} 个产品（{source_text}），"
        + MARKET_SAMPLE_SCOPE_NOTE.format(count=total)
    )

    return MarketOverviewResult(
        keyword=keyword_text,
        marketplace=marketplace_text,
        total_product_count=total,
        price_stats=price_stats,
        rating_stats=rating_stats,
        review_stats=review_stats,
        brand_count=brand_count,
        brand_concentration=brand_concentration,
        brand_concentration_sample_size=brand_concentration_sample_size,
        brand_concentration_reason=brand_concentration_reason,
        top_brands=top_brands,
        new_product_count=parsed.new_count,
        new_product_ratio=new_ratio,
        data_source=source_text,
        confidence=confidence,
        data_updated_at=updated_at,
        sample_note=sample_note,
        invalid_item_count=parsed.invalid_items,
        reason=None,
        notes=tuple(notes),
    )


__all__ = ["analyze_market_overview"]
