"""T-209 只读 Pipeline：重复幂等、并发隔离与最终状态可核对。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal

from research.pipeline import (
    DEFAULT_PIPELINE_TOOLS,
    StageKey,
    StageStatus,
    run_research_pipeline,
)
from pipeline_support import KEYWORD, SITE, build_sample, trend_series


def test_repeated_runs_are_idempotent_and_final_states_identical(tmp_path):
    sample = build_sample(tmp_path)
    first = run_research_pipeline(KEYWORD, SITE, sample=sample)

    for _ in range(4):
        again = run_research_pipeline(KEYWORD, SITE, sample=sample)
        assert again == first

    assert [stage.status for stage in first.stages] == [StageStatus.COMPLETED] * 9
    assert all(stage.status is not StageStatus.RUNNING for stage in first.stages)
    assert first.report == run_research_pipeline(KEYWORD, SITE, sample=sample).report


def test_concurrent_normal_termination_and_failure_runs_do_not_share_state(tmp_path):
    normal_sample = build_sample(tmp_path / "normal")
    down_sample = build_sample(tmp_path / "down", trend=trend_series(50, 40))

    def failing_category(*args, **kwargs):
        raise RuntimeError("并发样本类目穿透失败")

    failing_tools = replace(DEFAULT_PIPELINE_TOOLS, category=failing_category)

    def run(index: int):
        mode = index % 3
        if mode == 0:
            return "normal", run_research_pipeline(
                KEYWORD, SITE, sample=normal_sample
            )
        if mode == 1:
            return "failure", run_research_pipeline(
                KEYWORD, SITE, sample=normal_sample, tools=failing_tools
            )
        return "down", run_research_pipeline(
            KEYWORD, SITE, sample=down_sample
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(24)))

    normal_results = []
    failure_results = []
    down_results = []
    for mode, result in outcomes:
        if mode == "normal":
            normal_results.append(result)
        elif mode == "failure":
            failure_results.append(result)
        else:
            down_results.append(result)

        assert len(result.stages) == 9
        assert all(stage.status is not StageStatus.RUNNING for stage in result.stages)
        assert result.report

    assert len(normal_results) == 8
    assert len(failure_results) == 8
    assert len(down_results) == 8

    reference = normal_results[0]
    for result in normal_results:
        assert result == reference
        assert all(stage.status is StageStatus.COMPLETED for stage in result.stages)
        score = next(stage.result for stage in result.stages if stage.key is StageKey.SCORE)
        assert score.overall_score == Decimal("73.5")
        assert score.grade == "B"
        assert score.recommendation == "go"

    for result in failure_results:
        stages = {stage.key: stage for stage in result.stages}
        assert stages[StageKey.CATEGORY].status is StageStatus.FAILED
        assert stages[StageKey.CATEGORY].degradation_note == "类目穿透工具执行失败，已降级，其余阶段继续执行"
        assert "并发样本类目穿透失败" not in stages[StageKey.CATEGORY].degradation_note
        assert result.termination is None
        assert sum(
            1 for stage in result.stages if stage.status is StageStatus.COMPLETED
        ) == 8

    for result in down_results:
        assert result.termination is not None
        assert result.termination.kind == "trend_down"
        statuses = [stage.status for stage in result.stages]
        assert statuses[:2] == [StageStatus.COMPLETED, StageStatus.COMPLETED]
        assert statuses[2:] == [StageStatus.SKIPPED] * 7


def test_event_stream_records_running_and_final_stage_statuses(tmp_path):
    sample = build_sample(tmp_path)
    seen = []

    result = run_research_pipeline(KEYWORD, SITE, sample=sample, on_event=seen.append)

    assert seen == list(result.events)
    started = [event for event in result.events if event.event == "stage_started"]
    completed = [event for event in result.events if event.event == "stage_completed"]
    assert len(started) == 9
    assert len(completed) == 9
    assert [event.stage_key for event in started] == [stage.key for stage in result.stages]
    assert all(event.status is StageStatus.RUNNING for event in started)
    assert all(event.status is StageStatus.COMPLETED for event in completed)


def test_event_stream_marks_skipped_stages_without_started_events(tmp_path):
    sample = build_sample(tmp_path, trend=trend_series(50, 40))
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)

    started = [event for event in result.events if event.event == "stage_started"]
    skipped = [event for event in result.events if event.event == "stage_skipped"]
    assert [event.stage_key for event in started] == [
        StageKey.MARKET_OVERVIEW,
        StageKey.TREND,
    ]
    assert [event.stage_key for event in skipped] == [
        stage.key for stage in result.stages[2:]
    ]
    assert all(event.status is StageStatus.SKIPPED for event in skipped)
