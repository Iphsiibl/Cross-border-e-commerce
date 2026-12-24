"""T-202 意图识别与通用问答的数据模型（FR-001、FR-014）。

- 意图枚举固定为 11 种，按三类分流：完整调研（full_pipeline）、单工具查询
  （其余 9 种具体工具意图）与通用问答（qna）。
- 分类结果只读，附加参数递归冻结为只读结构，避免并发调用间共享可变状态。
- 降级标记 ``degraded`` 表示未得到合法 LLM 分类而回退为 qna；LLM 正常返回
  qna 时该标记为 False。降级原因只使用固定代码，不含用户输入、提示词、
  异常原文或堆栈。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

#: 模型调用默认超时（秒）。规格未给定数值，调用方可用 timeout 覆盖。
DEFAULT_LLM_TIMEOUT_SECONDS = 10.0

#: LLM 不可用时通用问答返回的固定可读提示（ACC-126）。
GENERAL_ANSWER_UNAVAILABLE_NOTICE = "问答服务暂不可用"


class IntentInputError(ValueError):
    """输入或调用参数非法：消息可读，不含提示词、密钥或内部堆栈。"""


class Intent(StrEnum):
    """FR-001 固定 11 种意图。"""

    FULL_PIPELINE = "full_pipeline"
    MARKET_OVERVIEW = "market_overview"
    TREND = "trend"
    COMPETITOR = "competitor"
    PROFIT = "profit"
    KEYWORD = "keyword"
    REVIEW = "review"
    SUPPLIER = "supplier"
    CATEGORY = "category"
    SCORE = "score"
    QNA = "qna"


class IntentCategory(StrEnum):
    """FR-002 三类分流：完整调研、单工具查询、通用问答。"""

    FULL_PIPELINE = "full_pipeline"
    SINGLE_TOOL = "single_tool"
    QNA = "qna"


_SINGLE_TOOL_INTENTS = frozenset(
    {
        Intent.MARKET_OVERVIEW,
        Intent.TREND,
        Intent.COMPETITOR,
        Intent.PROFIT,
        Intent.KEYWORD,
        Intent.REVIEW,
        Intent.SUPPLIER,
        Intent.CATEGORY,
        Intent.SCORE,
    }
)


def category_for(intent: Intent) -> IntentCategory:
    """把意图归入三类分流；非 Intent 值拒绝。"""
    if not isinstance(intent, Intent):
        raise IntentInputError("意图必须为固定 11 种之一")
    if intent is Intent.FULL_PIPELINE:
        return IntentCategory.FULL_PIPELINE
    if intent is Intent.QNA:
        return IntentCategory.QNA
    if intent in _SINGLE_TOOL_INTENTS:
        return IntentCategory.SINGLE_TOOL
    raise IntentInputError("意图必须为固定 11 种之一")


def freeze_value(value: object) -> object:
    """把嵌套映射、列表、集合递归转为只读结构。"""
    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: freeze_value(item) for key, item in value.items()}
        )
    if isinstance(value, (list, tuple)):
        return tuple(freeze_value(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(freeze_value(item) for item in value)
    return value


def freeze_mapping(mapping: Mapping[str, object]) -> Mapping[str, object]:
    """返回递归只读的附加参数映射。"""
    return MappingProxyType(
        {key: freeze_value(value) for key, value in mapping.items()}
    )


def _empty_params() -> Mapping[str, object]:
    return MappingProxyType({})


@dataclass(frozen=True)
class IntentResult:
    """FR-001 输出：intent、keyword、marketplace、additional_params。"""

    intent: Intent
    keyword: str
    marketplace: str
    additional_params: Mapping[str, object] = field(default_factory=_empty_params)
    degraded: bool = False
    degradation_reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.intent, Intent):
            try:
                normalized = Intent(str(self.intent).strip().lower())
            except ValueError:
                raise IntentInputError("意图必须为固定 11 种之一") from None
            object.__setattr__(self, "intent", normalized)
        if not isinstance(self.additional_params, Mapping):
            raise IntentInputError("附加参数必须为映射")
        object.__setattr__(
            self, "additional_params", freeze_mapping(self.additional_params)
        )

    @property
    def category(self) -> IntentCategory:
        """返回该意图所属的三类分流。"""
        return category_for(self.intent)


@dataclass(frozen=True)
class GeneralAnswer:
    """FR-014 输出：仅回答文本与可用状态，不含工具调用产生的结构化字段。"""

    text: str
    available: bool = True
