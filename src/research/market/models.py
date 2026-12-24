"""T-203 / FR-004、FR-005 只读数据模型、常量与错误类型。

规则来源：specs/assets/FR-004.yaml、FR-005.yaml 及 S-001 §8.1.4、§8.1.5。
口径：
- 首版仅使用获准的离线样本，不进行在线抓取（Q-016）；
- 无数据或数据源不可用时返回字段齐全的空统计结构与 Low 置信度并说明
  原因，不编造、不补 0（S-001 §9.7、§11.1）；
- 市场概览的品牌集中度按 FR-012 的 CR3 清洗与计算并输出有效样本量；
- 趋势方向仅由前后半段均值比值判定，不可获取时返回 stable + Low，
  不得误判为趋势下行；
- 全部对象不可变，计算纯只读，可安全并发调用。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from typing import Any

from finance.precision import fraction_decimal
from research.score import TrendPoint

MARKET_DATA_SOURCE = "Amazon 搜索结果（离线样本）"
TREND_DATA_SOURCE = "Google Trends（离线样本）"

#: 样本仅反映前 N 个产品时的范围说明（S-001 §8.1.4 L857）。
MARKET_SAMPLE_SCOPE_NOTE = "仅反映前 {count} 个产品，可能不完整"

#: 峰值月份最多输出的个数（对齐项目参考实现）。
PEAK_MONTH_LIMIT = 3


class MarketError(ValueError):
    """选品市场概览与趋势分析业务错误基类。"""


class InvalidMarketInput(MarketError):
    """输入非法：类型错误、格式非法或数值无法解析，拒绝计算并说明。"""


class Confidence(StrEnum):
    """数据置信度；无数据/断源一律为 Low。"""

    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class TrendDirection(StrEnum):
    """趋势方向（FR-005）。"""

    UP = "up"
    STABLE = "stable"
    DOWN = "down"


def _detail_value(value: object) -> object:
    if isinstance(value, Decimal):
        return format(value, "f")
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


@dataclass(frozen=True)
class MarketSampleItem:
    """Amazon 搜索结果页中的单个商品离线样本。

    price 缺失（None 或空白文本）时不计入价格统计；rating、review_count
    同理。is_new 为新品标记，缺失时按非新品处理。
    """

    asin: object = None
    title: object = None
    price: object = None
    rating: object = None
    review_count: object = None
    brand: object = None
    is_new: object = None


@dataclass(frozen=True)
class MarketSample:
    """FR-004 市场概览离线样本；available=False 表示数据源不可用。"""

    items: tuple[MarketSampleItem, ...] = ()
    available: bool = True
    reason: str | None = None
    source: object = None
    data_updated_at: object = None


@dataclass(frozen=True)
class PriceStats:
    """价格统计；无有效价格时数值为 None，不补 0。"""

    count: int
    mean: Decimal | None
    median: Decimal | None
    min: Decimal | None
    max: Decimal | None
    std_dev: Decimal | None
    missing_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "mean": _detail_value(self.mean),
            "median": _detail_value(self.median),
            "min": _detail_value(self.min),
            "max": _detail_value(self.max),
            "std_dev": _detail_value(self.std_dev),
            "missing_count": self.missing_count,
        }


@dataclass(frozen=True)
class RatingStats:
    """评分统计；无有效评分时数值为 None，不补 0。"""

    count: int
    mean: Decimal | None
    min: Decimal | None
    max: Decimal | None
    missing_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "mean": _detail_value(self.mean),
            "min": _detail_value(self.min),
            "max": _detail_value(self.max),
            "missing_count": self.missing_count,
        }


@dataclass(frozen=True)
class ReviewStats:
    """评论数统计；无有效评论数时数值为 None，不补 0。"""

    count: int
    total: int | None
    mean: Decimal | None
    median: Decimal | None
    min: int | None
    max: int | None
    missing_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "total": self.total,
            "mean": _detail_value(self.mean),
            "median": _detail_value(self.median),
            "min": self.min,
            "max": self.max,
            "missing_count": self.missing_count,
        }


@dataclass(frozen=True)
class BrandShare:
    """Top 品牌及其商品数（FR-012 清洗口径）。"""

    rank: int
    brand: str
    product_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "brand": self.brand,
            "product_count": self.product_count,
        }


@dataclass(frozen=True)
class MarketOverviewResult:
    """FR-004 市场概览输出。"""

    keyword: str
    marketplace: str
    total_product_count: int
    price_stats: PriceStats
    rating_stats: RatingStats
    review_stats: ReviewStats
    brand_count: int
    brand_concentration: Decimal | None
    brand_concentration_sample_size: int
    brand_concentration_reason: str | None
    top_brands: tuple[BrandShare, ...]
    new_product_count: int
    new_product_ratio: Decimal | None
    data_source: str
    confidence: Confidence
    data_updated_at: str | None
    sample_note: str
    invalid_item_count: int
    reason: str | None
    notes: tuple[str, ...]

    @property
    def available(self) -> bool:
        """样本中是否存在有效商品。"""
        return self.total_product_count > 0

    @property
    def empty(self) -> bool:
        """是否返回了空统计结构（数据源不可用或样本为空）。"""
        return not self.available

    @property
    def brand_concentration_percent(self) -> Decimal | None:
        """品牌集中度的百分数表示（如 0.6 -> 60）。"""
        if self.brand_concentration is None:
            return None
        return fraction_decimal(Fraction(self.brand_concentration) * 100)

    def to_dict(self) -> dict[str, Any]:
        return {
            "keyword": self.keyword,
            "marketplace": self.marketplace,
            "total_product_count": self.total_product_count,
            "price_stats": self.price_stats.to_dict(),
            "rating_stats": self.rating_stats.to_dict(),
            "review_stats": self.review_stats.to_dict(),
            "brand_count": self.brand_count,
            "brand_concentration": _detail_value(self.brand_concentration),
            "brand_concentration_percent": _detail_value(
                self.brand_concentration_percent
            ),
            "brand_concentration_sample_size": self.brand_concentration_sample_size,
            "brand_concentration_reason": self.brand_concentration_reason,
            "top_brands": [share.to_dict() for share in self.top_brands],
            "new_product_count": self.new_product_count,
            "new_product_ratio": _detail_value(self.new_product_ratio),
            "data_source": self.data_source,
            "confidence": self.confidence.value,
            "data_updated_at": self.data_updated_at,
            "sample_note": self.sample_note,
            "invalid_item_count": self.invalid_item_count,
            "available": self.available,
            "empty": self.empty,
            "reason": self.reason,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class PeakMonth:
    """峰值月份（按热度从高到低，最多三个，同值先取较早月份）。"""

    rank: int
    month: str
    value: Decimal

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "month": self.month,
            "value": _detail_value(self.value),
        }


@dataclass(frozen=True)
class TrendAnalysisResult:
    """FR-005 趋势分析输出。"""

    keyword: str
    marketplace: str
    start_month: str | None
    end_month: str | None
    direction: TrendDirection
    growth_rate: Decimal | None
    yoy_growth: Decimal | None
    peak_months: tuple[PeakMonth, ...]
    trend_data: tuple[TrendPoint, ...]
    data_source: str
    confidence: Confidence
    data_updated_at: str | None
    available: bool
    first_half_mean: Decimal | None
    second_half_mean: Decimal | None
    ratio: Decimal | None
    reason: str | None
    description: str
    notes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "keyword": self.keyword,
            "marketplace": self.marketplace,
            "start_month": self.start_month,
            "end_month": self.end_month,
            "direction": self.direction.value,
            "growth_rate": _detail_value(self.growth_rate),
            "yoy_growth": _detail_value(self.yoy_growth),
            "peak_months": [peak.to_dict() for peak in self.peak_months],
            "trend_data": [
                {"month": point.month, "value": _detail_value(point.value)}
                for point in self.trend_data
            ],
            "data_source": self.data_source,
            "confidence": self.confidence.value,
            "data_updated_at": self.data_updated_at,
            "available": self.available,
            "first_half_mean": _detail_value(self.first_half_mean),
            "second_half_mean": _detail_value(self.second_half_mean),
            "ratio": _detail_value(self.ratio),
            "reason": self.reason,
            "description": self.description,
            "notes": list(self.notes),
        }


__all__ = [
    "BrandShare",
    "Confidence",
    "InvalidMarketInput",
    "MARKET_DATA_SOURCE",
    "MARKET_SAMPLE_SCOPE_NOTE",
    "MarketError",
    "MarketOverviewResult",
    "MarketSample",
    "MarketSampleItem",
    "PEAK_MONTH_LIMIT",
    "PeakMonth",
    "PriceStats",
    "RatingStats",
    "ReviewStats",
    "TREND_DATA_SOURCE",
    "TrendAnalysisResult",
    "TrendDirection",
]
