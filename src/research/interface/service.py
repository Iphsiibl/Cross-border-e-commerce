"""T-210 / FR-017、FR-002 双端共用的选品调研服务。

依据 FR-017、FR-002、FR-003、FR-013、FR-018 与 S-001 §8.1.17、§15.3：

- **单一实现、两端复用**：CLI 与 Web 都调用本模块的 ``ResearchService.run``，
  同一输入因此得到同一份九阶段过程与同一份最终报告（ACC-010）；
- **意图路由复用 T-208**：把请求交给 ``research.tools.route_request``，并把
  T-209 的九阶段管线作为 ``pipeline`` 注入入口，因此单工具查询、完整调研与
  通用问答的分流、路径键拦截与降级标记都沿用已验收的路由契约；
- **意图识别**：注入模型调用时用 T-202 的 ``classify_intent``；未接入模型时按
  FR-017「输入问题 / 关键词」的口径在界面层降级判定：含问号视为问题
  （通用问答），其余视为关键词（完整调研）。该降级不冒充模型判断，结果中
  会标注降级原因；
- **阶段事件复用 T-209**：只转发 ``PipelineEvent``，页面与 CLI 不自行重算
  阶段状态，也不另造事件模型；
- **只读与保密**：服务只读离线样本与配置，不写业务数据；内部异常、堆栈与
  密钥不进入返回值，只给用户可读的安全文案（S-001 §11.3、§12.3）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
from types import MappingProxyType
from typing import Any

from research.config import ConfigError, ResearchConfig, load_config
from research.intent import Intent, IntentResult, classify_intent
from research.pipeline import PipelineEvent, PipelineResult, run_research_pipeline
from research.tools import RouteKind, RouteRequest, route_request

from .samples import (
    SCENARIO_DEFAULT,
    InterfaceInputError,
    build_pipeline_sample,
    build_pipeline_tools,
    validate_scenario,
)

#: 调研结果的三种呈现形态。
KIND_RESEARCH = "research"
KIND_TOOL = "tool"
KIND_ANSWER = "answer"

#: 未配置模型时的界面层降级原因。
SESSION_NOTICE = "会话仅保存在本机内存，重启失效。"
SAMPLE_NOTICE = (
    "固定离线样例取自包内授权数据。默认算例假设售价 40 美元、成本 12 美元，"
    "非真实报价。仅有 5 件具名商品，未达到竞争评分所需的 20 件，不提供总分和等级。"
)
OFFLINE_ROUTING_REASON = "未接入模型服务，按离线规则将关键词用于完整调研。"

_QUESTION_MARKS = ("？", "?")


@dataclass(frozen=True)
class StageView:
    """阶段视图：与 T-209 的阶段状态一一对应，不重新判定。"""

    key: str
    order: int
    label: str
    status: str
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "order": self.order,
            "label": self.label,
            "status": self.status,
            "note": self.note,
        }


@dataclass(frozen=True)
class ResearchOutcome:
    """一次交互的结果；CLI 与 Web 使用同一对象，保证两端一致。"""

    kind: str
    text: str
    stages: tuple[StageView, ...]
    degraded: bool
    degradation_reason: str | None
    keyword: str
    site: str
    language: str
    report_format: str | None = None
    termination: Mapping[str, Any] | None = None
    routing_degradation_reason: str | None = None

    @property
    def notice(self) -> str:
        parts = []
        if self.routing_degradation_reason:
            parts.append(f"路由降级说明：{self.routing_degradation_reason}")
        if self.kind == KIND_RESEARCH and self.degraded:
            parts.append("报告生成降级，已展示各阶段 JSON 汇总。")
        return " ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "stages": [stage.to_dict() for stage in self.stages],
            "degraded": self.degraded,
            "routing_degraded": bool(self.routing_degradation_reason),
            "routing_degradation_reason": self.routing_degradation_reason,
            "report_degraded": self.degraded if self.kind == KIND_RESEARCH else None,
            "notice": self.notice,
            "degradation_reason": self.degradation_reason,
            "keyword": self.keyword,
            "site": self.site,
            "language": self.language,
            "report_format": self.report_format,
            "termination": (
                None if self.termination is None else dict(self.termination)
            ),
        }


def _looks_like_question(text: str) -> bool:
    """判断输入是否属于 FR-017 所述的「问题」形态。"""
    return any(mark in text for mark in _QUESTION_MARKS)


def _stage_views(result: PipelineResult) -> tuple[StageView, ...]:
    return tuple(
        StageView(
            key=stage.key.value,
            order=stage.order,
            label=stage.label,
            status=stage.status.value,
            note=stage.degradation_note,
        )
        for stage in result.stages
    )


def _render_tool_data(data: Mapping[str, Any] | None) -> str:
    """单工具结果按结构化文本呈现，保持原样可核对。"""
    if not data:
        return "工具未返回可展示的结果。"
    return json.dumps(dict(data), ensure_ascii=False, indent=2)


#: 上游固定降级原因码到用户可读文案的映射（不暴露内部细节）。
DEGRADATION_TEXT: Mapping[str, str] = MappingProxyType(
    {
        "empty_input": "输入为空，已按通用问答处理。",
        "llm_unavailable": "模型服务未配置，已按输入口径处理。",
        "llm_timeout": "模型服务超时，已按输入口径处理。",
        "llm_error": "模型服务异常，已按输入口径处理。",
        "invalid_json": "意图识别结果无法解析，已按通用问答处理。",
        "invalid_intent": "意图无法识别，已按通用问答处理。",
        "invalid_field": "输入字段无法识别，已按通用问答处理。",
    }
)


def readable_reason(reason: str | None) -> str | None:
    """把上游降级原因码转换为用户可读文案；未知码按原样保留。"""
    if not reason:
        return None
    return DEGRADATION_TEXT.get(reason, reason)


class ResearchService:
    """双端共用的只读调研服务。"""

    def __init__(
        self,
        *,
        config: ResearchConfig | None = None,
        llm: Callable[[str], object] | None = None,
        sample_builder: Callable[..., Any] = build_pipeline_sample,
        tools_builder: Callable[..., Any] = build_pipeline_tools,
    ) -> None:
        self._config = config if config is not None else load_config()
        self._llm = llm
        self._sample_builder = sample_builder
        self._tools_builder = tools_builder

    @property
    def config(self) -> ResearchConfig:
        """当前生效配置（只读）。"""
        return self._config

    @property
    def llm_configured(self) -> bool:
        """是否配置了模型服务；未配置时界面层按 FR-017 输入口径降级判定。"""
        return self._llm is not None

    def config_display(self) -> Mapping[str, str]:
        """返回配置生效值；密钥只显示「已配置 / 未配置」。"""
        return self._config.display_values()

    # -- 意图判定 -----------------------------------------------------------
    def _intent_result(self, text: str) -> IntentResult:
        """识别意图：优先用 T-202 的模型分类，未配置模型时按输入口径降级。"""
        if self._llm is not None:
            return classify_intent(
                text, llm=self._llm, config=self._config
            )
        keyword = text.strip()
        if _looks_like_question(keyword):
            return IntentResult(
                intent=Intent.QNA,
                keyword=keyword,
                marketplace=self._config.site,
                additional_params={},
                degraded=True,
                degradation_reason="未接入模型服务，按离线规则将含问号的输入转为通用问答。",
            )
        return IntentResult(
            intent=Intent.FULL_PIPELINE,
            keyword=keyword,
            marketplace=self._config.site,
            additional_params={},
            degraded=True,
            degradation_reason=OFFLINE_ROUTING_REASON,
        )

    # -- 主流程 -------------------------------------------------------------
    def run(
        self,
        text: object,
        *,
        scenario: object = SCENARIO_DEFAULT,
        on_event: Callable[[PipelineEvent], object] | None = None,
    ) -> ResearchOutcome:
        """执行一次交互并返回结果；异常只以可读文案对外。"""
        if not isinstance(text, str) or not text.strip():
            raise InterfaceInputError("关键词无效：须为非空文本")
        keyword = text.strip()
        checked_scenario = validate_scenario(scenario)

        holder: dict[str, PipelineResult] = {}

        def pipeline(
            pipeline_keyword: str,
            marketplace: str,
            language: str = "zh",
        ) -> PipelineResult:
            sample = self._sample_builder(checked_scenario, pipeline_keyword)
            tools = self._tools_builder(checked_scenario)
            result = run_research_pipeline(
                pipeline_keyword,
                marketplace,
                config=self._config,
                sample=sample,
                tools=tools,
                language=language,
                on_event=on_event,
            )
            holder["result"] = result
            return result

        try:
            intent_result = self._intent_result(keyword)
            route_result = route_request(
                RouteRequest(
                    intent=intent_result.intent.value,
                    keyword=intent_result.keyword,
                    marketplace=intent_result.marketplace,
                    additional_params=intent_result.additional_params,
                    original_input=keyword,
                ),
                raw_input=keyword,
                llm=self._llm,
                pipeline=pipeline,
            )
        except InterfaceInputError:
            raise
        except ConfigError as error:
            raise InterfaceInputError(str(error)) from None
        except Exception:  # noqa: BLE001 - 内部异常只给可读文案
            raise InterfaceInputError("调研执行失败，请稍后重试或转人工处理") from None

        routing_reason = readable_reason(
            route_result.degradation_reason or intent_result.degradation_reason
        )
        result = holder.get("result")
        if route_result.route is RouteKind.FULL_PIPELINE and result is not None:
            termination = (
                None if result.termination is None else result.termination.to_dict()
            )
            return ResearchOutcome(
                kind=KIND_RESEARCH,
                text=result.report,
                stages=_stage_views(result),
                degraded=result.degraded,
                routing_degradation_reason=routing_reason,
                degradation_reason="报告生成降级" if result.degraded else None,
                keyword=result.keyword,
                site=result.site,
                language=result.language,
                report_format=result.report_format,
                termination=(
                    None if termination is None else MappingProxyType(termination)
                ),
            )

        if route_result.route is RouteKind.SINGLE_TOOL:
            return ResearchOutcome(
                kind=KIND_TOOL,
                text=_render_tool_data(route_result.to_dict().get("data")),
                stages=(),
                degraded=route_result.degraded,
                degradation_reason=readable_reason(route_result.degradation_reason),
                keyword=route_result.keyword,
                site=route_result.marketplace,
                language="zh",
            )

        return ResearchOutcome(
            kind=KIND_ANSWER,
            text=route_result.text or "问答服务暂不可用",
            stages=(),
            degraded=route_result.degraded or intent_result.degraded,
            degradation_reason=routing_reason,
            routing_degradation_reason=routing_reason,
            keyword=route_result.keyword,
            site=route_result.marketplace,
            language="zh",
        )


__all__ = [
    "DEGRADATION_TEXT",
    "KIND_ANSWER",
    "KIND_RESEARCH",
    "KIND_TOOL",
    "OFFLINE_ROUTING_REASON",
    "ResearchOutcome",
    "ResearchService",
    "StageView",
    "readable_reason",
]
