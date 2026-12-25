"""T-209 / FR-003、FR-013 九阶段调研 Pipeline 的只读数据模型。

口径：
- 阶段顺序固定为市场概览 → 趋势分析 → 类目穿透 → 竞品分析 → 评论分析 →
  关键词研究 → 利润测算 → 供应商寻源 → 综合评分（FR-003）；
- 只在获准的离线样本与可替换工具函数上运行，首版站点仅 US（Q-008、Q-016）；
- 提前终止仍产生报告，后续阶段标为跳过；维度不全不出综合评分与等级；
- 全部对象不可变，管线不写共享状态，可安全并发调用。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any

from research.competition import (
    DEFAULT_MAX_REVIEWS,
    analyze_competitors,
    analyze_reviews,
    build_category_tree,
)
from research.market import (
    MarketSample,
    analyze_market_overview,
    analyze_trend,
)
from research.margin import FbaFeeTable, estimate_margin
from research.score import (
    SupplyRequirement,
    TrendSeries,
    score_selection,
)
from research.sourcing import (
    ExchangeRate,
    PriceRange,
    research_keywords,
    source_suppliers,
)


class PipelineError(ValueError):
    """Pipeline 业务错误基类；消息可读，不含内部堆栈或密钥。"""


class PipelineInputError(PipelineError):
    """输入非法：关键词、站点、样本或报告参数不符合契约。"""


class StageKey(StrEnum):
    """九阶段固定键（用于结果、事件与降级 JSON 汇总）。"""

    MARKET_OVERVIEW = "market_overview"
    TREND = "trend"
    CATEGORY = "category"
    COMPETITORS = "competitors"
    REVIEWS = "reviews"
    KEYWORDS = "keywords"
    PROFIT = "profit"
    SUPPLIERS = "suppliers"
    SCORE = "score"


#: 固定阶段顺序与中文标签（FR-003）。
STAGE_ORDER: tuple[StageKey, ...] = (
    StageKey.MARKET_OVERVIEW,
    StageKey.TREND,
    StageKey.CATEGORY,
    StageKey.COMPETITORS,
    StageKey.REVIEWS,
    StageKey.KEYWORDS,
    StageKey.PROFIT,
    StageKey.SUPPLIERS,
    StageKey.SCORE,
)

STAGE_LABELS: Mapping[StageKey, str] = MappingProxyType(
    {
        StageKey.MARKET_OVERVIEW: "市场概览",
        StageKey.TREND: "趋势分析",
        StageKey.CATEGORY: "类目穿透",
        StageKey.COMPETITORS: "竞品分析",
        StageKey.REVIEWS: "评论分析",
        StageKey.KEYWORDS: "关键词研究",
        StageKey.PROFIT: "利润测算",
        StageKey.SUPPLIERS: "供应商寻源",
        StageKey.SCORE: "综合评分",
    }
)


class StageStatus(StrEnum):
    """阶段执行状态（与 FR-017 Web 步骤条状态一致）。"""

    RUNNING = "运行中"
    COMPLETED = "完成"
    FAILED = "失败"
    SKIPPED = "跳过"


#: 提前终止类型（FR-003 / §9.1）。
TERMINATION_TREND_DOWN = "trend_down"
TERMINATION_PROFIT_BELOW_TARGET = "profit_below_target"

REPORT_FORMAT_MARKDOWN = "markdown"
REPORT_FORMAT_JSON_SUMMARY = "json_summary"

#: 报告生成失败的固定降级说明（不包含异常原文、堆栈或密钥）。
REPORT_DEGRADED_REASON = "报告生成失败（模型超时、异常或返回空），已降级为各模块 JSON 汇总"


@dataclass(frozen=True)
class MarginRequest:
    """FR-010 利润测算入参；缺失售价或成本时保持 None，由工具请求补充。"""

    price: object = None
    cost: object = None
    size_tier: object = None
    category: object = None
    shipping_fee: object = None
    tax_rate: object = None
    storage_fee: object = None
    commission_rate: object = None
    minimum_commission: object = None
    weight: object = None
    dimensions: object = None
    effective_on: object = None
    fee_table: FbaFeeTable | None = None
    example: bool = False
    site: object = None
    currency: object = None


@dataclass(frozen=True)
class SourcingRequest:
    """FR-011 供应商寻源入参及 FR-012 供应链评分需求。"""

    product_name: object = None
    price_range: PriceRange | None = None
    moq: object = None
    platform: object = None
    suppliers_path: str | Path | None = None
    exchange_rate: ExchangeRate | None = None
    requirement: SupplyRequirement | None = None


@dataclass(frozen=True)
class PipelineSample:
    """九阶段调研的获准离线样本集合；未提供时各阶段按空数据降级。"""

    market: MarketSample | None = None
    trend: TrendSeries | None = None
    trend_start_month: str | None = None
    trend_end_month: str | None = None
    trend_data_updated_at: str | None = None
    category_node: str | None = None
    category_depth: int | None = None
    category_path: str | Path | None = None
    competitor_asins: tuple[str, ...] | str | None = None
    competitor_path: str | Path | None = None
    max_reviews: int = DEFAULT_MAX_REVIEWS
    reviews_path: str | Path | None = None
    simulated_path: str | Path | None = None
    allow_simulated_fallback: bool = False
    max_keywords: int = 20
    suggestions_path: str | Path | None = None
    preset_path: str | Path | None = None
    margin: MarginRequest | None = None
    sourcing: SourcingRequest | None = None
    competition_aliases: Mapping[str, str] | None = None
    stage_updated_at: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )

    def __post_init__(self) -> None:
        if not isinstance(self.stage_updated_at, Mapping):
            raise PipelineInputError("stage_updated_at 须为映射")
        object.__setattr__(
            self,
            "stage_updated_at",
            MappingProxyType(dict(self.stage_updated_at)),
        )
        if self.competition_aliases is not None:
            if not isinstance(self.competition_aliases, Mapping):
                raise PipelineInputError("competition_aliases 须为映射或 None")
            object.__setattr__(
                self,
                "competition_aliases",
                MappingProxyType(dict(self.competition_aliases)),
            )


@dataclass(frozen=True)
class PipelineTools:
    """可替换的上游工具函数；默认依次调用已验收的公开接口。"""

    market_overview: Callable[..., Any] = analyze_market_overview
    trend: Callable[..., Any] = analyze_trend
    category: Callable[..., Any] = build_category_tree
    competitors: Callable[..., Any] = analyze_competitors
    reviews: Callable[..., Any] = analyze_reviews
    keywords: Callable[..., Any] = research_keywords
    profit: Callable[..., Any] = estimate_margin
    suppliers: Callable[..., Any] = source_suppliers
    score: Callable[..., Any] = score_selection


DEFAULT_PIPELINE_TOOLS = PipelineTools()


@dataclass(frozen=True)
class Termination:
    """提前终止结论：触发值、依据、阈值来源与建议（Q-017）。"""

    kind: str
    stage_key: StageKey
    trigger_value: str
    basis: str
    suggestion: str
    threshold_source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "stage_key": self.stage_key.value,
            "trigger_value": self.trigger_value,
            "basis": self.basis,
            "suggestion": self.suggestion,
            "threshold_source": self.threshold_source,
        }


@dataclass(frozen=True)
class StageRecord:
    """单个阶段的最终执行记录；result 为对应上游公开结果对象或 None。"""

    key: StageKey
    order: int
    label: str
    status: StageStatus
    result: Any = None
    degradation_note: str | None = None
    notes: tuple[str, ...] = ()
    data_updated_at: str | None = None

    @property
    def completed(self) -> bool:
        return self.status is StageStatus.COMPLETED

    def to_dict(self) -> dict[str, Any]:
        from .report import serialize_result

        return {
            "key": self.key.value,
            "order": self.order,
            "label": self.label,
            "status": self.status.value,
            "degradation_note": self.degradation_note,
            "notes": list(self.notes),
            "data_updated_at": self.data_updated_at,
            "result": (
                None if self.result is None else serialize_result(self.result)
            ),
        }


@dataclass(frozen=True)
class PipelineEvent:
    """阶段事件流条目：运行中 / 完成 / 失败 / 跳过。"""

    event: str
    stage_key: StageKey
    order: int
    label: str
    status: StageStatus
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "stage_key": self.stage_key.value,
            "order": self.order,
            "label": self.label,
            "status": self.status.value,
            "note": self.note,
        }


@dataclass(frozen=True)
class ReportContext:
    """传给可替换报告生成器的只读上下文。"""

    keyword: str
    site: str
    stages: tuple[StageRecord, ...]
    termination: Termination | None
    language: str = "zh"

    def to_dict(self) -> dict[str, Any]:
        return {
            "keyword": self.keyword,
            "language": self.language,
            "site": self.site,
            "stages": [stage.to_dict() for stage in self.stages],
            "termination": (
                None if self.termination is None else self.termination.to_dict()
            ),
        }


@dataclass(frozen=True)
class PipelineResult:
    """九阶段调研最终结果与报告；只读对象，可安全并发持有。"""

    keyword: str
    site: str
    stages: tuple[StageRecord, ...]
    termination: Termination | None
    report: str
    report_format: str
    degraded: bool
    events: tuple[PipelineEvent, ...] = ()
    language: str = "zh"

    @property
    def stage_map(self) -> Mapping[StageKey, StageRecord]:
        return MappingProxyType({stage.key: stage for stage in self.stages})

    def stage(self, key: StageKey) -> StageRecord | None:
        for stage in self.stages:
            if stage.key is key:
                return stage
        return None

    @property
    def stage_statuses(self) -> Mapping[StageKey, StageStatus]:
        return MappingProxyType(
            {stage.key: stage.status for stage in self.stages}
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "keyword": self.keyword,
            "language": self.language,
            "site": self.site,
            "report_format": self.report_format,
            "degraded": self.degraded,
            "termination": (
                None if self.termination is None else self.termination.to_dict()
            ),
            "stages": {
                stage.key.value: stage.to_dict() for stage in self.stages
            },
            "events": [event.to_dict() for event in self.events],
        }


__all__ = [
    "DEFAULT_PIPELINE_TOOLS",
    "MarginRequest",
    "PipelineError",
    "PipelineEvent",
    "PipelineInputError",
    "PipelineResult",
    "PipelineSample",
    "PipelineTools",
    "REPORT_DEGRADED_REASON",
    "REPORT_FORMAT_JSON_SUMMARY",
    "REPORT_FORMAT_MARKDOWN",
    "ReportContext",
    "STAGE_LABELS",
    "STAGE_ORDER",
    "SourcingRequest",
    "StageKey",
    "StageRecord",
    "StageStatus",
    "TERMINATION_PROFIT_BELOW_TARGET",
    "TERMINATION_TREND_DOWN",
    "Termination",
]
