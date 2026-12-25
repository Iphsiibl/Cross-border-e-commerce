"""T-204 / FR-006～008 类目穿透、竞品分析与评论分析的只读数据模型。

规则来源：specs/assets/FR-006.yaml、FR-007.yaml、FR-008.yaml 及已确认口径
Q-006（作为 FR-003 依赖纳入）、Q-016（首版仅使用获准的离线样本）；
销量估算公式与质量评分权重规格未定义，按离线估算参数实现；月周期标识
白名单见 Q-137，未知周期不得当作月销量。

- 全部对象不可变（frozen dataclass + MappingProxyType），只读计算，可安全并发调用；
- 类目 BSR 基准线与类目规模估计统一带「估计值」标注；
- 竞品预估销量统一带「估算」与统计周期标注，仅当周期明确为月且已按件/月计算
  时提供月销量，周期未知或非月口径不视为月销量；
- 数据不足或不可获取时返回空结构与 Low 置信度并附说明，不编造结果（C-04）。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Mapping

ESTIMATE_LABEL = "估计值"
SALES_ESTIMATE_LABEL = "估算"
SIMULATED_DATA_LABEL = "模拟数据"
CONFIDENCE_HIGH = "High"
CONFIDENCE_MEDIUM = "Medium"
CONFIDENCE_LOW = "Low"

DATA_SOURCE_OFFLINE = "offline_sample"
DATA_SOURCE_SIMULATED = "simulated"
DATA_SOURCE_NONE = "none"

SALES_UNIT_MONTHLY_PIECES = "件/月"


class CompetitionError(ValueError):
    """类目穿透、竞品分析与评论分析的业务错误基类。"""


class CompetitionInputError(CompetitionError):
    """输入非法：节点、深度、ASIN、站点、最大评论数或数据类型不符合契约。"""


class CompetitionDataError(CompetitionError):
    """离线样本结构或取值非法：拒绝使用，不编造业务结果。"""


def _decimal_text(value: Decimal) -> str:
    return format(value, "f")


@dataclass(frozen=True)
class Estimate:
    """带估计标注的离线类目估计值（BSR 基准线或类目规模）。"""

    value: int
    unit: str
    label: str = ESTIMATE_LABEL

    def __str__(self) -> str:
        return f"{self.value} {self.unit}（{self.label}）"

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value, "unit": self.unit, "label": self.label}


@dataclass(frozen=True)
class CategoryNode:
    """类目树节点（FR-006）：名称、节点 ID、层级、BSR 基准线、规模估计与子节点。"""

    name: str
    node_id: str
    level: int
    bsr_benchmark: Estimate
    estimated_category_size: Estimate
    children: tuple["CategoryNode", ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "node_id": self.node_id,
            "level": self.level,
            "bsr_benchmark": self.bsr_benchmark.to_dict(),
            "estimated_category_size": self.estimated_category_size.to_dict(),
            "children": [child.to_dict() for child in self.children],
        }


@dataclass(frozen=True)
class CategoryTreeResult:
    """类目穿透输出；节点不存在或数据不可用时为空树并说明，不回退根类目树。"""

    requested_node: str | None
    depth: int | None
    tree: tuple[CategoryNode, ...]
    found: bool
    message: str
    notes: tuple[str, ...] = ()
    source: str = "离线样本"

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_node": self.requested_node,
            "depth": self.depth,
            "tree": [node.to_dict() for node in self.tree],
            "found": self.found,
            "message": self.message,
            "notes": list(self.notes),
            "estimated": True,
            "source": self.source,
        }


@dataclass(frozen=True)
class EstimatedSales:
    """竞品预估销量（FR-007）：带「估算」与统计周期标注。

    规格未定义销量估算公式；本实现按离线估算参数给出数值。
    仅当样本显式声明周期属于 Q-137 的月周期白名单（month、monthly、
    per_month、月、件/月）且已按件/月估算时，``value`` 与 ``monthly_sales``
    才给出月销量；周期未知或非月口径时 ``value`` 为 None，不得当作月销量使用。
    """

    value: int | None
    period: str | None
    unit: str | None = SALES_UNIT_MONTHLY_PIECES
    label: str = SALES_ESTIMATE_LABEL
    method: str | None = None
    note: str | None = None

    def __post_init__(self) -> None:
        if self.period != "month":
            object.__setattr__(self, "unit", None)

    @property
    def is_monthly(self) -> bool:
        return self.period == "month" and self.value is not None

    @property
    def monthly_sales(self) -> int | None:
        """供 FR-012 需求评分复用的月销量（件/月）；非月口径返回 None。"""
        return self.value if self.is_monthly else None

    def __str__(self) -> str:
        period_text = "月" if self.period == "month" else (self.period or "未知")
        value_text = (
            "无月销量估算值" if self.value is None else f"{self.value} {self.unit}"
        )
        return f"{value_text}（{self.label}，统计周期：{period_text}）"

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "period": self.period,
            "period_label": "月" if self.period == "month" else "未知",
            "unit": self.unit,
            "label": self.label,
            "method": self.method,
            "is_monthly": self.is_monthly,
            "note": self.note,
        }


@dataclass(frozen=True)
class Competitor:
    """单个竞品详情（§14.1.1 竞品信息字段）。"""

    asin: str
    title: str
    price: Decimal
    rating: Decimal | None
    review_count: int | None
    bsr: int | None
    estimated_sales: EstimatedSales
    brand: str | None
    listing_quality_score: int

    @property
    def monthly_sales(self) -> int | None:
        return self.estimated_sales.monthly_sales

    def to_dict(self) -> dict[str, Any]:
        return {
            "asin": self.asin,
            "title": self.title,
            "price": _decimal_text(self.price),
            "rating": None if self.rating is None else _decimal_text(self.rating),
            "review_count": self.review_count,
            "bsr": self.bsr,
            "estimated_sales": self.estimated_sales.to_dict(),
            "brand": self.brand,
            "listing_quality_score": self.listing_quality_score,
        }


@dataclass(frozen=True)
class PriceRange:
    """竞品价格区间；空样本时最小与最大均为 None，不补 0。"""

    min: Decimal | None
    max: Decimal | None
    currency: str = "USD"

    def to_dict(self) -> dict[str, Any]:
        return {
            "min": None if self.min is None else _decimal_text(self.min),
            "max": None if self.max is None else _decimal_text(self.max),
            "currency": self.currency,
        }


@dataclass(frozen=True)
class CompetitorAnalysisResult:
    """竞品分析输出，包含可供 FR-008 复用的 ASIN 列表。"""

    site: str
    keyword: str | None
    competitors: tuple[Competitor, ...]
    price_range: PriceRange
    avg_rating: Decimal | None
    confidence: str
    asins: tuple[str, ...]
    missing_asins: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    source: str = "离线样本"

    @property
    def competitor_count(self) -> int:
        return len(self.competitors)

    @property
    def price_min(self) -> Decimal | None:
        return self.price_range.min

    @property
    def price_max(self) -> Decimal | None:
        return self.price_range.max

    def to_dict(self) -> dict[str, Any]:
        return {
            "site": self.site,
            "keyword": self.keyword,
            "competitors": [item.to_dict() for item in self.competitors],
            "competitor_count": self.competitor_count,
            "price_range": self.price_range.to_dict(),
            "avg_rating": (
                None if self.avg_rating is None else _decimal_text(self.avg_rating)
            ),
            "confidence": self.confidence,
            "asins": list(self.asins),
            "missing_asins": list(self.missing_asins),
            "notes": list(self.notes),
            "source": self.source,
            "estimated": True,
        }


@dataclass(frozen=True)
class KeywordPoint:
    """评论关键词提及次数（称赞点或抱怨点）。"""

    keyword: str
    count: int

    def to_dict(self) -> dict[str, Any]:
        return {"keyword": self.keyword, "count": self.count}


@dataclass(frozen=True)
class ReviewAnalysisResult:
    """评论分析输出（FR-008 / §14.1.1 评论洞察）。"""

    asins: tuple[str, ...]
    site: str
    analyzed_review_count: int
    avg_rating: Decimal | None
    rating_distribution: Mapping[int, int]
    sentiment_scores: Mapping[str, Decimal | None]
    top_praise_points: tuple[KeywordPoint, ...]
    top_pain_points: tuple[KeywordPoint, ...]
    improvement_suggestions: tuple[str, ...]
    confidence: str
    message: str
    notes: tuple[str, ...] = ()
    simulated: bool = False
    data_label: str | None = None
    data_source: str = DATA_SOURCE_NONE

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "rating_distribution",
            MappingProxyType(dict(self.rating_distribution)),
        )
        object.__setattr__(
            self,
            "sentiment_scores",
            MappingProxyType(dict(self.sentiment_scores)),
        )

    @property
    def asin(self) -> str | None:
        """单 ASIN 输入时返回该 ASIN；多 ASIN 或空输入返回 None。"""
        return self.asins[0] if len(self.asins) == 1 else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "asin": self.asin,
            "asins": list(self.asins),
            "site": self.site,
            "analyzed_review_count": self.analyzed_review_count,
            "avg_rating": (
                None if self.avg_rating is None else _decimal_text(self.avg_rating)
            ),
            "rating_distribution": {
                str(star): self.rating_distribution.get(star, 0)
                for star in range(1, 6)
            },
            "sentiment_scores": {
                key: None if value is None else _decimal_text(value)
                for key, value in self.sentiment_scores.items()
            },
            "top_praise_points": [
                point.to_dict() for point in self.top_praise_points
            ],
            "top_pain_points": [point.to_dict() for point in self.top_pain_points],
            "improvement_suggestions": list(self.improvement_suggestions),
            "confidence": self.confidence,
            "message": self.message,
            "notes": list(self.notes),
            "simulated": self.simulated,
            "data_label": self.data_label,
            "data_source": self.data_source,
        }


__all__ = [
    "CONFIDENCE_HIGH",
    "CONFIDENCE_LOW",
    "CONFIDENCE_MEDIUM",
    "CategoryNode",
    "CategoryTreeResult",
    "CompetitionDataError",
    "CompetitionError",
    "CompetitionInputError",
    "Competitor",
    "CompetitorAnalysisResult",
    "DATA_SOURCE_NONE",
    "DATA_SOURCE_OFFLINE",
    "DATA_SOURCE_SIMULATED",
    "ESTIMATE_LABEL",
    "EstimatedSales",
    "Estimate",
    "KeywordPoint",
    "PriceRange",
    "ReviewAnalysisResult",
    "SALES_ESTIMATE_LABEL",
    "SALES_UNIT_MONTHLY_PIECES",
    "SIMULATED_DATA_LABEL",
]
