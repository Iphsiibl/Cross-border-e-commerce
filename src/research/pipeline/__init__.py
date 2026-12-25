"""T-209 九阶段选品调研 Pipeline（FR-003、FR-012、FR-013）。

公开接口：
- ``run_research_pipeline``：按固定九阶段顺序执行离线调研，生成 Markdown
  报告；提前终止仍输出报告并标记后续阶段跳过；单个工具失败按 ACC-021
  降级；报告生成失败时降级为包含九个阶段键的 JSON 汇总；
- ``PipelineSample`` / ``PipelineTools``：获准离线样本与可替换上游工具；
- ``StageKey`` / ``StageStatus`` / ``StageRecord`` / ``PipelineResult``：
  阶段与最终结果的只读模型。
"""

from .models import (
    DEFAULT_PIPELINE_TOOLS,
    REPORT_DEGRADED_REASON,
    REPORT_FORMAT_JSON_SUMMARY,
    REPORT_FORMAT_MARKDOWN,
    STAGE_LABELS,
    STAGE_ORDER,
    TERMINATION_PROFIT_BELOW_TARGET,
    TERMINATION_TREND_DOWN,
    MarginRequest,
    PipelineError,
    PipelineEvent,
    PipelineInputError,
    PipelineResult,
    PipelineSample,
    PipelineTools,
    ReportContext,
    SourcingRequest,
    StageKey,
    StageRecord,
    StageStatus,
    Termination,
)
from .report import build_degraded_summary, render_markdown_report, serialize_result
from .runner import run_research_pipeline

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
    "build_degraded_summary",
    "render_markdown_report",
    "run_research_pipeline",
    "serialize_result",
]
