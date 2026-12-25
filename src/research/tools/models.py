"""T-208 / FR-002 意图路由的数据模型、固定标记与不可变辅助。

规则来源：specs/assets/FR-002.yaml 与 S-001 §8.1.2、§7.1.2、§11.1、§17
ACC-008、ACC-102；Q-003（D-001，按卖家业务场景做离线验证，课堂常量不作
运行默认值）。

- 输入为 FR-001 输出的意图分类结果（intent、keyword、marketplace、
  additional_params），也可用等价的 ``RouteRequest`` 或映射表达；未知意图值
  按原样保留，用于降级标记与结果核对。
- 输出路径固定为完整调研（full_pipeline）、单工具查询（single_tool）与
  通用问答（qna）；单工具失败或意图无对应工具时降级为通用问答并带固定
  降级标记，不暴露异常原文、堆栈或提示词。
- 降级不改变用户原始输入、关键词、站点与附加参数；结果对象、附加参数与
  结构化数据递归不可变，只读无副作用，可安全并发调用。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from research.intent import GeneralAnswer

#: 完整调研意图值（FR-002 / FR-003）。
FULL_PIPELINE_INTENT = "full_pipeline"

#: 通用问答意图值（FR-002 / FR-014）。
QNA_INTENT = "qna"

#: 九类单工具意图值，顺序与 FR-002 一致（FR-004～FR-012）。
SINGLE_TOOL_INTENTS: tuple[str, ...] = (
    "market_overview",
    "trend",
    "category",
    "competitor",
    "review",
    "keyword",
    "profit",
    "supplier",
    "score",
)

#: 单工具（或完整流程）执行抛出异常时的降级标记模板（ACC-102）。
TOOL_FAILURE_MARKER = "{intent} 工具失败已降级"

#: 意图不在工具映射中时的降级标记模板（ACC-102）。
TOOL_UNMAPPED_MARKER = "{intent} 无对应工具已降级"

#: 完整调研意图未注入流程函数时的降级标记模板。
PIPELINE_UNAVAILABLE_MARKER = "{intent} 流程未接入已降级"


class RouteInputError(ValueError):
    """路由请求或调用参数非法：消息可读，不含提示词、密钥或内部堆栈。"""


class RouteKind(StrEnum):
    """FR-002 的三类处理路径。"""

    FULL_PIPELINE = "full_pipeline"
    SINGLE_TOOL = "single_tool"
    QNA = "qna"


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
    """返回递归只读的映射。"""
    return MappingProxyType(
        {key: freeze_value(value) for key, value in mapping.items()}
    )


def _empty_params() -> Mapping[str, object]:
    return MappingProxyType({})


def _jsonable(value: object) -> object:
    """把只读结构转为 JSON 可序列化数据；未知对象降级为文本表示。"""
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [_jsonable(item) for item in sorted(value, key=str)]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


@dataclass(frozen=True)
class RouteRequest:
    """一次路由请求；数字、日期等对象型工具入参放入 additional_params。"""

    intent: object
    keyword: str = ""
    marketplace: str = "US"
    additional_params: Mapping[str, object] = field(default_factory=_empty_params)
    original_input: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.intent, str):
            raise RouteInputError("意图必须为文本或 Intent")
        if not isinstance(self.keyword, str):
            raise RouteInputError("关键词必须为文本")
        if not isinstance(self.marketplace, str):
            raise RouteInputError("站点必须为文本")
        if not isinstance(self.additional_params, Mapping):
            raise RouteInputError("附加参数必须为映射")
        if self.original_input is not None and not isinstance(
            self.original_input, str
        ):
            raise RouteInputError("用户原始输入必须为文本或 None")
        object.__setattr__(
            self, "additional_params", freeze_mapping(self.additional_params)
        )


@dataclass(frozen=True)
class RouteResult:
    """FR-002 路由结果：单工具结构化数据、通用问答文本或完整调研结果。"""

    intent: str
    route: RouteKind
    original_input: str
    keyword: str
    marketplace: str
    additional_params: Mapping[str, object] = field(default_factory=_empty_params)
    tool: str | None = None
    data: Mapping[str, object] | None = None
    answer: GeneralAnswer | None = None
    degraded: bool = False
    degradation_reason: str | None = None
    raw_result: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.route, RouteKind):
            raise RouteInputError("路由路径必须为 RouteKind")
        if not isinstance(self.additional_params, Mapping):
            raise RouteInputError("附加参数必须为映射")
        object.__setattr__(
            self, "additional_params", freeze_mapping(self.additional_params)
        )
        if self.data is not None:
            if not isinstance(self.data, Mapping):
                raise RouteInputError("结构化数据必须为映射")
            object.__setattr__(self, "data", freeze_mapping(self.data))

    @property
    def degradation_marker(self) -> str | None:
        """降级标记；未降级时为 None（与 degradation_reason 同值）。"""
        return self.degradation_reason if self.degraded else None

    @property
    def text(self) -> str | None:
        """通用问答文本；降级时在前面附降级标记，单工具路径为 None。"""
        if self.answer is None:
            return None
        if self.degraded and self.degradation_reason:
            return f"{self.degradation_reason}：{self.answer.text}"
        return self.answer.text

    def to_dict(self) -> dict[str, Any]:
        """转为可直接 JSON 序列化的结果字典。"""
        return {
            "intent": self.intent,
            "route": self.route.value,
            "tool": self.tool,
            "degraded": self.degraded,
            "degradation_reason": self.degradation_reason,
            "degradation_marker": self.degradation_marker,
            "original_input": self.original_input,
            "keyword": self.keyword,
            "marketplace": self.marketplace,
            "additional_params": _jsonable(self.additional_params),
            "data": None if self.data is None else _jsonable(self.data),
            "answer": (
                None
                if self.answer is None
                else {"text": self.answer.text, "available": self.answer.available}
            ),
            "text": self.text,
        }


__all__ = [
    "FULL_PIPELINE_INTENT",
    "PIPELINE_UNAVAILABLE_MARKER",
    "QNA_INTENT",
    "RouteInputError",
    "RouteKind",
    "RouteRequest",
    "RouteResult",
    "SINGLE_TOOL_INTENTS",
    "TOOL_FAILURE_MARKER",
    "TOOL_UNMAPPED_MARKER",
    "freeze_mapping",
    "freeze_value",
]
