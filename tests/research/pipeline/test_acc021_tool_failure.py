"""T-209 / FR-003 ACC-021 单工具失败降级且不中断九阶段流程。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from research.pipeline import (
    DEFAULT_PIPELINE_TOOLS,
    StageKey,
    StageStatus,
    run_research_pipeline,
)
from pipeline_support import KEYWORD, SITE, build_sample, report_section


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("fallback", [False, True])
def test_stage_failure_keeps_internal_details_out_of_events_and_reports(
    tmp_path, language, fallback
):
    marker = "private-test-configuration-7319"
    events = []

    def fail(**kwargs):
        raise RuntimeError(marker)

    result = run_research_pipeline(
        KEYWORD, SITE, sample=build_sample(tmp_path), language=language,
        tools=replace(DEFAULT_PIPELINE_TOOLS, profit=fail),
        on_event=events.append, report_generator=(lambda ctx: "") if fallback else None,
    )
    failed = next(event for event in events if event.event == "stage_failed")
    assert failed.stage_key is StageKey.PROFIT
    assert failed.note and marker not in failed.note
    assert marker not in str(result.to_dict())
    assert marker not in result.report
    assert result.degraded is fallback
    assert result.stages[-1].status is StageStatus.COMPLETED


def test_acc021_category_tool_exception_marks_failed_with_note_and_continues(tmp_path):
    sample = build_sample(tmp_path)

    def failing_category(*args, **kwargs):
        raise RuntimeError("类目穿透示例服务不可用")

    tools = replace(DEFAULT_PIPELINE_TOOLS, category=failing_category)
    result = run_research_pipeline(KEYWORD, SITE, sample=sample, tools=tools)
    stages = {stage.key: stage for stage in result.stages}

    category = stages[StageKey.CATEGORY]
    assert category.status is StageStatus.FAILED
    assert category.result is None
    assert category.degradation_note is not None
    assert category.degradation_note == "类目穿透工具执行失败，已降级，其余阶段继续执行"
    assert "类目穿透示例服务不可用" not in str(result.to_dict())
    assert "降级" in category.degradation_note

    completed = [
        stage
        for stage in result.stages
        if stage.status is StageStatus.COMPLETED
    ]
    assert len(completed) == 8
    assert stages[StageKey.SCORE].status is StageStatus.COMPLETED
    assert stages[StageKey.SCORE].result is not None

    assert result.termination is None
    assert result.report_format == "markdown"
    assert result.degraded is False
    assert "失败" in report_section(result.report, "执行摘要")
    assert "类目穿透：失败" in result.report
    assert category.degradation_note in result.report


def test_acc021_termination_reason_is_not_trend_down_for_tool_failure(tmp_path):
    sample = build_sample(tmp_path)

    def failing_category(*args, **kwargs):
        raise TimeoutError("类目穿透工具超时")

    tools = replace(DEFAULT_PIPELINE_TOOLS, category=failing_category)
    result = run_research_pipeline(KEYWORD, SITE, sample=sample, tools=tools)

    assert result.termination is None
    assert all(
        termination_kind != "trend_down"
        for termination_kind in [None if result.termination is None else result.termination.kind]
    )
    for stage in result.stages:
        if stage.key is not StageKey.CATEGORY:
            assert stage.status is StageStatus.COMPLETED


def test_acc021_profit_tool_failure_degrades_to_missing_dimension_without_termination(tmp_path):
    sample = build_sample(tmp_path)

    def failing_profit(**kwargs):
        raise RuntimeError("利润测算服务不可用")

    tools = replace(DEFAULT_PIPELINE_TOOLS, profit=failing_profit)
    result = run_research_pipeline(KEYWORD, SITE, sample=sample, tools=tools)
    stages = {stage.key: stage for stage in result.stages}

    assert stages[StageKey.PROFIT].status is StageStatus.FAILED
    assert "降级" in stages[StageKey.PROFIT].degradation_note
    assert result.termination is None
    assert stages[StageKey.SUPPLIERS].status is StageStatus.COMPLETED
    assert stages[StageKey.SCORE].status is StageStatus.COMPLETED
    score = stages[StageKey.SCORE].result
    assert score.overall_score is None
    assert score.grade is None
    assert score.recommendation is None
    assert "profit" in score.missing_dimensions
    score_section = report_section(result.report, "综合评分与建议")
    assert "73.5" not in score_section
    assert "等级" not in score_section


def test_acc021_competitor_failure_still_runs_reviews_and_score(tmp_path):
    sample = build_sample(tmp_path)

    def failing_competitors(*args, **kwargs):
        raise ValueError("竞品离线样本结构错误")

    tools = replace(DEFAULT_PIPELINE_TOOLS, competitors=failing_competitors)
    result = run_research_pipeline(KEYWORD, SITE, sample=sample, tools=tools)
    stages = {stage.key: stage for stage in result.stages}

    assert stages[StageKey.COMPETITORS].status is StageStatus.FAILED
    assert stages[StageKey.REVIEWS].status is StageStatus.COMPLETED
    assert stages[StageKey.REVIEWS].result.asins == ()
    assert stages[StageKey.SCORE].status is StageStatus.COMPLETED
    assert result.termination is None
    assert result.report_format == "markdown"
