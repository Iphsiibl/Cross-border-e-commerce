"""T-204 / FR-007 竞品分析：价格区间、平均评分、Listing 质量评分与预估销量（ACC-111、112）。

口径：
- 首版仅使用离线样本（Q-016）；样本按关键词或 ASIN 列表查找，未知 ASIN 与
  未知关键词不编造竞品，空结果返回空列表、竞品数量 0 与 Low 置信度（C-04、§9.7）；
- Listing 质量评分满分 100，按离线规则 v1 由标题长度（20）、五点描述数量
  （20）、图片数量（25）、视频（15）与 A+ 页面（20）加总；未给出的维度按缺失
  计 0 分，不下调满分也不补分。该权重为离线估算参数，未按真实类目校准；
- 预估销量基于 BSR 或评论数估算并标注「估算」：先看 BSR 分段（离线估算表
  v1，上限含端点），无 BSR 时回退评论数乘以固定系数；两者都缺失或为 0 时
  不给出数值，不补 0。公式为离线估算参数，未按真实类目校准；
- 预估销量必须带统计周期：仅当样本周期标识属于 Q-137 确认的月周期白名单
  （month、monthly、per_month、月、件/月，大小写折叠并去首尾空白）时才给出
  件/月月销量；白名单外或周期未知时 value 为 None，不得当作月销量（ACC-112）；
- 站点经 ``research.config.validate_site`` 校验，首版仅支持 US，其余在执行前拒绝；
- 只读且确定性，可并发调用；样本文件缺失或不可解析时降级为空结果与说明，
  样本结构非法时抛出数据错误。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from research.config import validate_site

from .catalog import COMPETITORS_FILE, load_json_mapping, resolve_data_path
from .models import (
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    Competitor,
    CompetitorAnalysisResult,
    CompetitionDataError,
    CompetitionInputError,
    EstimatedSales,
    PriceRange,
)

#: 离线 BSR → 预估月销量（件/月）分段表 v1，上限含端点；未校准。
BSR_MONTHLY_SALES_BANDS: tuple[tuple[int, int], ...] = (
    (100, 3000),
    (500, 1200),
    (1000, 600),
    (5000, 200),
    (10000, 80),
    (50000, 20),
)
#: BSR 超过最后一段上限时的预估月销量（件/月）。
BSR_OVER_LAST_MONTHLY_SALES = 5
#: 无 BSR 时按评论数估算月销量的固定系数（件/月 / 条评论），未校准。
REVIEW_COUNT_MONTHLY_SALES_FACTOR = 5

#: Q-137 已确认的月周期标识白名单；识别时去首尾空白并大小写折叠。
_MONTHLY_PERIODS = frozenset({"month", "monthly", "per_month", "月", "件/月"})

LISTING_QUALITY_MAX_SCORE = 100
_TITLE_POINTS = ((60, 20), (30, 15), (15, 10), (1, 5))
_BULLET_POINTS = ((5, 20), (3, 14), (1, 7))
_IMAGE_POINTS = ((7, 25), (4, 18), (1, 10))
_VIDEO_POINTS = 15
_A_PLUS_POINTS = 20

_ESTIMATE_NOTE = "竞品数据来自离线样本，预估销量为估算值，Listing 质量评分为离线估算，仅供人工决策参考"


def _decimal_text(value: Decimal) -> str:
    return format(value, "f")


def _parse_decimal(
    raw: object,
    field_name: str,
    context: str,
    *,
    required: bool,
) -> Decimal | None:
    if raw is None:
        if required:
            raise CompetitionDataError(f"竞品数据{context}缺少 {field_name}")
        return None
    if isinstance(raw, bool) or isinstance(raw, float):
        raise CompetitionDataError(
            f"竞品数据{context}的 {field_name} 禁止使用布尔值或浮点数，请使用十进制文本"
        )
    if isinstance(raw, Decimal):
        value = raw
    elif isinstance(raw, int):
        value = Decimal(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            if required:
                raise CompetitionDataError(f"竞品数据{context}的 {field_name} 不能为空")
            return None
        try:
            value = Decimal(text)
        except (InvalidOperation, ValueError):
            raise CompetitionDataError(
                f"竞品数据{context}的 {field_name} 必须为数字，实际值 {raw!r}"
            ) from None
    else:
        raise CompetitionDataError(
            f"竞品数据{context}的 {field_name} 类型无效：{type(raw).__name__}"
        )
    if not value.is_finite():
        raise CompetitionDataError(f"竞品数据{context}的 {field_name} 必须为有限数字")
    return value


def _require_text(raw: Mapping[str, Any], key: str, context: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CompetitionDataError(f"竞品数据{context}的 {key} 必须为非空字符串")
    return value.strip()


def _parse_rating(raw: object, context: str) -> Decimal | None:
    rating = _parse_decimal(raw, "rating", context, required=False)
    if rating is None:
        return None
    if rating <= 0 or rating > 5:
        raise CompetitionDataError(
            f"竞品数据{context}的 rating 必须大于 0 且不超过 5，实际值 {raw!r}"
        )
    return rating


def _parse_optional_int(
    raw: object,
    field_name: str,
    context: str,
    *,
    minimum: int,
    nonpositive_as_none: bool = False,
) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise CompetitionDataError(
            f"竞品数据{context}的 {field_name} 必须为整数，实际值 {raw!r}"
        )
    if raw < minimum:
        raise CompetitionDataError(
            f"竞品数据{context}的 {field_name} 必须不小于 {minimum}，实际值 {raw!r}"
        )
    if nonpositive_as_none and raw == 0:
        return None
    return raw


def _optional_count(raw: Mapping[str, Any], key: str, context: str) -> int:
    value = raw.get(key)
    if value is None:
        return 0
    if isinstance(value, bool):
        raise CompetitionDataError(f"竞品数据{context}的 {key} 不能为布尔值")
    if isinstance(value, int):
        if value < 0:
            raise CompetitionDataError(f"竞品数据{context}的 {key} 不能为负数")
        return value
    if isinstance(value, (list, tuple)):
        return len(value)
    raise CompetitionDataError(
        f"竞品数据{context}的 {key} 必须为非负整数或数组"
    )


def _flag(raw: Mapping[str, Any], key: str, context: str) -> bool:
    value = raw.get(key, False)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise CompetitionDataError(f"竞品数据{context}的 {key} 必须为布尔值")
    return value


def _first_band_points(value: int, bands: tuple[tuple[int, int], ...]) -> int:
    for upper, points in bands:
        if value >= upper:
            return points
    return 0


def compute_listing_quality_score(
    *,
    title: str,
    bullet_count: int,
    image_count: int,
    has_video: bool,
    has_a_plus: bool,
) -> int:
    """Listing 质量评分离线规则 v1，满分 100（权重未按真实类目校准）。"""
    score = _first_band_points(len(title.strip()), _TITLE_POINTS)
    score += _first_band_points(bullet_count, _BULLET_POINTS)
    score += _first_band_points(image_count, _IMAGE_POINTS)
    if has_video:
        score += _VIDEO_POINTS
    if has_a_plus:
        score += _A_PLUS_POINTS
    assert 0 <= score <= LISTING_QUALITY_MAX_SCORE
    return score


def _bsr_monthly_sales(bsr: int) -> int:
    for upper, sales in BSR_MONTHLY_SALES_BANDS:
        if bsr <= upper:
            return sales
    return BSR_OVER_LAST_MONTHLY_SALES


def _estimate_sales(
    raw: Mapping[str, Any],
    context: str,
    bsr: int | None,
    review_count: int | None,
) -> EstimatedSales:
    raw_period = raw.get("period")
    if raw_period is None:
        return EstimatedSales(
            value=None,
            period=None,
            method=None,
            note="统计周期未知，不视为月销量",
        )
    if not isinstance(raw_period, str):
        raise CompetitionDataError(
            f"竞品数据{context}的 period 必须为字符串或为空，实际值 {raw_period!r}"
        )
    period = raw_period.strip().casefold()
    if not period:
        return EstimatedSales(
            value=None,
            period=None,
            method=None,
            note="统计周期未知，不视为月销量",
        )
    if period not in _MONTHLY_PERIODS:
        return EstimatedSales(
            value=None,
            period=period,
            method=None,
            note=f"统计周期为 {period}，非月销量口径，不按月销量提供",
        )
    if bsr is not None and bsr > 0:
        return EstimatedSales(
            value=_bsr_monthly_sales(bsr),
            period="month",
            method="bsr",
        )
    if review_count is not None and review_count > 0:
        return EstimatedSales(
            value=review_count * REVIEW_COUNT_MONTHLY_SALES_FACTOR,
            period="month",
            method="review_count",
        )
    return EstimatedSales(
        value=None,
        period="month",
        method=None,
        note="缺少 BSR 与评论数，无法估算月销量",
    )


def _parse_product(raw: object, seen_asins: set[str]) -> Competitor:
    if not isinstance(raw, Mapping):
        raise CompetitionDataError("竞品数据 products 的元素必须为 JSON 对象")
    asin = _require_text(raw, "asin", "产品")
    if asin in seen_asins:
        raise CompetitionDataError(f"竞品数据存在重复 ASIN：{asin}")
    seen_asins.add(asin)
    context = f" {asin} "

    raw_title = raw.get("title", "")
    if raw_title is None:
        raw_title = ""
    if not isinstance(raw_title, str):
        raise CompetitionDataError(f"竞品数据{context}的 title 必须为字符串")
    title = raw_title.strip()

    price = _parse_decimal(raw.get("price"), "price", context, required=True)
    assert price is not None
    if price < 0:
        raise CompetitionDataError(f"竞品数据{context}的 price 不能为负数")
    rating = _parse_rating(raw.get("rating"), context)
    review_count = _parse_optional_int(
        raw.get("review_count"), "review_count", context, minimum=0
    )
    bsr = _parse_optional_int(
        raw.get("bsr"),
        "bsr",
        context,
        minimum=0,
        nonpositive_as_none=True,
    )

    raw_brand = raw.get("brand")
    if raw_brand is None:
        brand = None
    elif isinstance(raw_brand, str):
        brand = raw_brand.strip() or None
    else:
        raise CompetitionDataError(f"竞品数据{context}的 brand 必须为字符串")

    bullet_count = _optional_count(raw, "bullets", context)
    image_count = _optional_count(raw, "images", context)
    has_video = _flag(raw, "has_video", context)
    has_a_plus = _flag(raw, "has_a_plus", context)
    quality = compute_listing_quality_score(
        title=title,
        bullet_count=bullet_count,
        image_count=image_count,
        has_video=has_video,
        has_a_plus=has_a_plus,
    )
    sales = _estimate_sales(raw, context, bsr, review_count)
    return Competitor(
        asin=asin,
        title=title,
        price=price,
        rating=rating,
        review_count=review_count,
        bsr=bsr,
        estimated_sales=sales,
        brand=brand,
        listing_quality_score=quality,
    )


def _parse_catalog(
    data: Mapping[str, Any],
) -> tuple[dict[str, Competitor], dict[str, tuple[str, ...]], str, str]:
    raw_products = data.get("products")
    if not isinstance(raw_products, list):
        raise CompetitionDataError("竞品数据的 products 必须为数组")
    seen_asins: set[str] = set()
    products: dict[str, Competitor] = {}
    for raw in raw_products:
        competitor = _parse_product(raw, seen_asins)
        products[competitor.asin] = competitor

    raw_keywords = data.get("keywords", {})
    if raw_keywords is None:
        raw_keywords = {}
    if not isinstance(raw_keywords, Mapping):
        raise CompetitionDataError("竞品数据的 keywords 必须为对象")
    keywords: dict[str, tuple[str, ...]] = {}
    for key, value in raw_keywords.items():
        if not isinstance(key, str) or not key.strip():
            raise CompetitionDataError("竞品数据 keywords 的键必须为非空字符串")
        if not isinstance(value, list):
            raise CompetitionDataError(f"竞品数据关键词 {key} 的 ASIN 列表必须为数组")
        asins: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise CompetitionDataError(f"竞品数据关键词 {key} 含非法 ASIN")
            asins.append(item.strip())
        keywords[key.strip()] = tuple(asins)

    currency_raw = data.get("currency", "USD")
    if not isinstance(currency_raw, str) or not currency_raw.strip():
        raise CompetitionDataError("竞品数据的 currency 必须为非空字符串")
    currency = currency_raw.strip().upper()

    source_raw = data.get("source", "离线样本")
    source = source_raw.strip() if isinstance(source_raw, str) and source_raw.strip() else "离线样本"
    return products, keywords, currency, source


def normalize_asins(value: object) -> tuple[str, ...]:
    """规范化 ASIN 字符串或序列：去空白、按首次出现去重、顺序稳定。"""
    if value is None:
        return ()
    if isinstance(value, str):
        text = value.strip()
        return (text,) if text else ()
    if isinstance(value, (bytes, bytearray, Mapping)):
        raise CompetitionInputError("ASIN 列表必须为字符串或字符串序列")
    if not isinstance(value, Iterable):
        raise CompetitionInputError("ASIN 列表必须为字符串或字符串序列")
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise CompetitionInputError(
                f"ASIN 必须为字符串，实际类型 {type(item).__name__}"
            )
        text = item.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return tuple(result)


def _empty_result(
    *,
    site: str,
    keyword: str | None,
    currency: str,
    notes: tuple[str, ...],
    missing_asins: tuple[str, ...] = (),
    source: str = "离线样本",
) -> CompetitorAnalysisResult:
    return CompetitorAnalysisResult(
        site=site,
        keyword=keyword,
        competitors=(),
        price_range=PriceRange(min=None, max=None, currency=currency),
        avg_rating=None,
        confidence=CONFIDENCE_LOW,
        asins=(),
        missing_asins=missing_asins,
        notes=notes,
        source=source,
    )


def analyze_competitors(
    keyword: str | None = None,
    asins: str | Iterable[str] | None = None,
    site: str = "US",
    *,
    data_path: str | Path | None = None,
) -> CompetitorAnalysisResult:
    """按关键词或 ASIN 列表分析竞品；只读、确定性、可并发调用。"""
    normalized_site = validate_site(site, item="站点")

    if keyword is not None and not isinstance(keyword, str):
        raise CompetitionInputError("关键词必须为字符串或留空")
    normalized_keyword = keyword.strip() if isinstance(keyword, str) else None
    if normalized_keyword == "":
        normalized_keyword = None
    requested_asins = normalize_asins(asins)

    path = resolve_data_path(COMPETITORS_FILE, data_path)
    data = load_json_mapping(path)
    if data is None:
        return _empty_result(
            site=normalized_site,
            keyword=normalized_keyword,
            currency="USD",
            notes=("竞品样本数据缺失或无法读取，返回空列表，未编造竞品",),
            missing_asins=requested_asins,
        )

    products, keywords, currency, source = _parse_catalog(data)

    if requested_asins:
        candidates = requested_asins
        missing = tuple(asin for asin in candidates if asin not in products)
    elif normalized_keyword is not None:
        if normalized_keyword not in keywords:
            return _empty_result(
                site=normalized_site,
                keyword=normalized_keyword,
                currency=currency,
                notes=(
                    f"未找到关键词「{normalized_keyword}」对应的竞品数据，未编造竞品",
                ),
                source=source,
            )
        candidates = normalize_asins(keywords[normalized_keyword])
        missing = tuple(asin for asin in candidates if asin not in products)
    else:
        return _empty_result(
            site=normalized_site,
            keyword=None,
            currency=currency,
            notes=("未提供关键词或 ASIN，返回空列表，未编造竞品",),
            source=source,
        )

    matched = tuple(asin for asin in candidates if asin in products)
    if not matched:
        notes = ["未找到指定条件对应的竞品数据，未编造竞品"]
        if missing:
            notes.append(f"未找到以下 ASIN，未编造竞品：{'、'.join(missing)}")
        return _empty_result(
            site=normalized_site,
            keyword=normalized_keyword,
            currency=currency,
            notes=tuple(notes),
            missing_asins=missing,
            source=source,
        )

    competitors = tuple(products[asin] for asin in matched)
    prices = [item.price for item in competitors]
    ratings = [item.rating for item in competitors if item.rating is not None]
    avg_rating: Decimal | None = None
    if ratings:
        avg_rating = (sum(ratings, Decimal(0)) / Decimal(len(ratings))).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )

    notes = [_ESTIMATE_NOTE]
    if missing:
        notes.append(f"未找到以下 ASIN，未编造竞品：{'、'.join(missing)}")

    return CompetitorAnalysisResult(
        site=normalized_site,
        keyword=normalized_keyword,
        competitors=competitors,
        price_range=PriceRange(
            min=min(prices),
            max=max(prices),
            currency=currency,
        ),
        avg_rating=avg_rating,
        confidence=CONFIDENCE_MEDIUM,
        asins=matched,
        missing_asins=missing,
        notes=tuple(notes),
        source=source,
    )


__all__ = [
    "BSR_MONTHLY_SALES_BANDS",
    "BSR_OVER_LAST_MONTHLY_SALES",
    "LISTING_QUALITY_MAX_SCORE",
    "REVIEW_COUNT_MONTHLY_SALES_FACTOR",
    "analyze_competitors",
    "compute_listing_quality_score",
    "normalize_asins",
]
