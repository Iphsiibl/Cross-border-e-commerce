"""T-207 / FR-012 五维综合评分的只读数据模型与常量。

规则来源：specs/assets/FR-012.yaml（selection_score_v1.0，Q-019/Q-040/Q-041）。
- 五维权重固定：市场需求 30%、趋势 15%、竞争 25%、利润 20%、供应链 10%；
- 总分 >=80 A、>=65 B、>=50 C、<50 D；A/B -> go，C -> caution，D -> abandon；
- 任一维度缺失时说明缺项，不补零、不重排权重、不输出总分、等级或综合动作；
- 全部对象不可变，纯只读计算，可安全并发调用。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from types import MappingProxyType
from typing import Any, Mapping

from finance.precision import fraction_decimal

SCORE_VERSION = "selection_score_v1.0"

DIMENSION_ORDER: tuple[str, ...] = (
    "demand",
    "trend",
    "competition",
    "profit",
    "supply_chain",
)

DIMENSION_LABELS: Mapping[str, str] = MappingProxyType(
    {
        "demand": "市场需求",
        "trend": "趋势",
        "competition": "竞争",
        "profit": "利润",
        "supply_chain": "供应链",
    }
)

WEIGHTS: Mapping[str, Decimal] = MappingProxyType(
    {
        "demand": Decimal("0.30"),
        "trend": Decimal("0.15"),
        "competition": Decimal("0.25"),
        "profit": Decimal("0.20"),
        "supply_chain": Decimal("0.10"),
    }
)

GRADE_LABELS: Mapping[str, str] = MappingProxyType(
    {
        "A": "强烈推荐",
        "B": "推荐",
        "C": "谨慎",
        "D": "不建议",
    }
)

ACTION_NOTE = "推荐动作仅供人工决策，不触发采购或投放"


class ScoreError(ValueError):
    """综合评分业务错误基类。"""


class InvalidScoreInput(ScoreError):
    """输入非法：类型错误、得分越界或原始指标无法解析，拒绝计算并说明。"""


class Grade(StrEnum):
    """等级（FR-012）。"""

    A = "A"
    B = "B"
    C = "C"
    D = "D"


class Recommendation(StrEnum):
    """推荐动作（FR-012、Q-040），仅供人工判断。"""

    GO = "go"
    CAUTION = "caution"
    ABANDON = "abandon"


def _detail_value(value: object) -> object:
    if isinstance(value, Decimal):
        return format(value, "f")
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


@dataclass(frozen=True)
class DimensionScore:
    """单个维度的原值、得分、权重与缺项说明。"""

    dimension: str
    label: str
    weight: Decimal
    raw_value: Decimal | None = None
    score: Decimal | None = None
    missing_reason: str | None = None
    details: tuple[tuple[str, object], ...] = ()

    @property
    def available(self) -> bool:
        """该维度是否得到有效得分。"""
        return self.score is not None

    @property
    def weighted_score(self) -> Decimal | None:
        """加权得分；维度缺失时为 None，不补零。"""
        if self.score is None:
            return None
        return fraction_decimal(Fraction(self.score) * Fraction(self.weight))

    def to_dict(self) -> dict[str, Any]:
        weighted = self.weighted_score
        return {
            "dimension": self.dimension,
            "label": self.label,
            "raw_value": None if self.raw_value is None else format(self.raw_value, "f"),
            "score": None if self.score is None else format(self.score, "f"),
            "weight": format(self.weight, "f"),
            "weighted_score": None if weighted is None else format(weighted, "f"),
            "missing_reason": self.missing_reason,
            "details": {
                str(key): _detail_value(value) for key, value in self.details
            },
        }


@dataclass(frozen=True)
class SelectionScoreResult:
    """五维综合评分输出（FR-012）。"""

    score_version: str
    entries: tuple[DimensionScore, ...]
    overall_score: Decimal | None
    grade: Grade | None
    recommendation: Recommendation | None
    decision_advice: str
    missing_dimensions: tuple[str, ...]
    keyword: str | None = None
    notes: tuple[str, ...] = ()
    model_note: str | None = None

    @property
    def complete(self) -> bool:
        """五维齐全且已得到总分时为真。"""
        return self.overall_score is not None

    @property
    def score_breakdown(self) -> dict[str, Decimal | None]:
        return {entry.dimension: entry.score for entry in self.entries}

    @property
    def raw_values(self) -> dict[str, Decimal | None]:
        return {entry.dimension: entry.raw_value for entry in self.entries}

    @property
    def weights(self) -> dict[str, Decimal]:
        return {entry.dimension: entry.weight for entry in self.entries}

    @property
    def weighted_scores(self) -> dict[str, Decimal | None]:
        return {entry.dimension: entry.weighted_score for entry in self.entries}

    @property
    def missing_reasons(self) -> dict[str, str]:
        return {
            entry.dimension: entry.missing_reason
            for entry in self.entries
            if entry.missing_reason is not None
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "score_version": self.score_version,
            "keyword": self.keyword,
            "overall_score": (
                None if self.overall_score is None else format(self.overall_score, "f")
            ),
            "score_breakdown": {
                entry.dimension: entry.to_dict() for entry in self.entries
            },
            "weights": {
                entry.dimension: format(entry.weight, "f") for entry in self.entries
            },
            "grade": None if self.grade is None else self.grade.value,
            "recommendation": (
                None
                if self.recommendation is None
                else self.recommendation.value
            ),
            "decision_advice": self.decision_advice,
            "missing_dimensions": list(self.missing_dimensions),
            "missing_reasons": dict(self.missing_reasons),
            "notes": list(self.notes),
            "model_note": self.model_note,
        }


# ---------------------------------------------------------------------------
# 原始指标输入模型（FR-007 / FR-005 / FR-004 / FR-010 / FR-011）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DemandObservation:
    """FR-007 竞品预估月销量观测；周期须明确为月，ERP 自有销量仅作核对。"""

    asin: object = None
    estimated_monthly_sales: object = None
    period: object = None
    site: object = None
    keyword: object = None
    source: object = "market"


@dataclass(frozen=True)
class TrendPoint:
    """单个完整自然月的趋势观测（月份格式 YYYY-MM）。"""

    month: object
    value: object


@dataclass(frozen=True)
class TrendSeries:
    """FR-005 趋势序列；stable + Low 回退来源不可作为有效观测。"""

    points: tuple[TrendPoint, ...] = ()
    available: bool = True
    confidence: object = None
    direction: object = None
    fallback: bool = False
    reason: str | None = None

    @classmethod
    def unavailable(cls, reason: str | None = None) -> "TrendSeries":
        return cls(
            points=(),
            available=False,
            confidence="Low",
            direction="stable",
            reason=reason or "趋势来源不可用",
        )


@dataclass(frozen=True)
class CompetitorListing:
    """FR-004 搜索结果中的单个 ASIN 与品牌。"""

    asin: object
    brand: object = None


@dataclass(frozen=True)
class ProfitInput:
    """FR-010 利润测算原始字段；缺失必要字段时不出利润分。"""

    price: object = None
    product_cost: object = None
    commission: object = None
    fba_fee: object = None
    storage_fee: object = None
    shipping_fee: object = None
    tariff: object = None
    target_margin_percent: object = Decimal("25")
    currency: object = "USD"
    example_only: bool = False


@dataclass(frozen=True)
class SupplyRequirement:
    """FR-012 供应链有效供应商判定条件。"""

    product_name: object
    spec: object
    target_price: object
    quantity: object
    target_currency: object = "USD"


@dataclass(frozen=True)
class SupplierQuote:
    """FR-011 供应商报价；ERP 报价须显式启用且有效，外部寻源不强制 ERP 字段。"""

    supplier_id: object
    product_name: object
    spec: object
    unit_price: object
    currency: object
    moq: object
    supplier_name: object = None
    min_order_amount: object = None
    fx_rate_to_target: object = None
    fx_source: object = None
    fx_date: object = None
    source: object = "external"
    enabled: object = None
    valid: object = None
    compliant: object = None


@dataclass(frozen=True)
class SupplySearchResult:
    """FR-011 供应商查询结果；查询失败或无法判定有效性时不出供应链分。"""

    quotes: tuple[SupplierQuote, ...] = ()
    query_succeeded: bool = True
    validity_determined: bool = True
    reason: str | None = None


__all__ = [
    "ACTION_NOTE",
    "CompetitorListing",
    "DIMENSION_LABELS",
    "DIMENSION_ORDER",
    "DemandObservation",
    "DimensionScore",
    "GRADE_LABELS",
    "Grade",
    "InvalidScoreInput",
    "ProfitInput",
    "Recommendation",
    "SCORE_VERSION",
    "ScoreError",
    "SelectionScoreResult",
    "SupplierQuote",
    "SupplyRequirement",
    "SupplySearchResult",
    "TrendPoint",
    "TrendSeries",
    "WEIGHTS",
]
