"""T-209 / FR-013 报告生成降级为九阶段 JSON 汇总（ACC-124）与终止报告（ACC-125）。"""

from __future__ import annotations

import json
import threading
import time

import pytest

from research.pipeline import StageKey, StageStatus, run_research_pipeline
from pipeline_support import (
    KEYWORD,
    SITE,
    STAGE_KEYS,
    build_sample,
    report_section,
    trend_series,
)


def test_acc124_report_generator_timeout_degrades_to_json_with_nine_stage_keys(tmp_path):
    sample = build_sample(tmp_path)

    def failing_generator(context):
        raise TimeoutError("LLM 报告超时 INTERNAL_STACK_MARKER")

    result = run_research_pipeline(
        KEYWORD, SITE, sample=sample, report_generator=failing_generator
    )

    assert result.degraded is True
    assert result.report_format == "json_summary"
    assert "INTERNAL_STACK_MARKER" not in result.report
    assert "Traceback" not in result.report

    payload = json.loads(result.report)
    assert payload["degraded"] is True
    assert payload["report_format"] == "json_summary"
    assert payload["keyword"] == KEYWORD
    assert payload["site"] == SITE
    for key in STAGE_KEYS:
        assert key in payload, key
        assert payload[key]["status"] == "完成"
        assert payload[key]["result"] is not None

    assert payload["market_overview"]["result"]["total_product_count"] == 30
    assert payload["trend"]["result"]["direction"] == "stable"
    assert payload["competitors"]["result"]["asins"][0] == "B00000000"
    assert payload["score"]["result"]["score_version"] == "selection_score_v1.0"
    assert payload["score"]["result"]["overall_score"] == "73.5"
    assert payload["score"]["result"]["grade"] == "B"
    assert payload["score"]["result"]["recommendation"] == "go"


@pytest.mark.parametrize("output", ["", "   \n\t", None, 123])
def test_acc124_empty_or_non_text_generator_output_degrades(tmp_path, output):
    sample = build_sample(tmp_path)

    def bad_generator(context):
        return output

    result = run_research_pipeline(
        KEYWORD, SITE, sample=sample, report_generator=bad_generator
    )
    assert result.degraded is True
    assert result.report_format == "json_summary"
    payload = json.loads(result.report)
    assert payload["degraded"] is True
    for key in STAGE_KEYS:
        assert key in payload


def test_acc124_slow_report_generator_is_cut_off_by_timeout(tmp_path):
    sample = build_sample(tmp_path)
    release = threading.Event()

    def slow_generator(context):
        release.wait(5)
        return "## 执行摘要\n应为超时前的旧内容"

    started = time.monotonic()
    try:
        result = run_research_pipeline(
            KEYWORD,
            SITE,
            sample=sample,
            report_generator=slow_generator,
            report_timeout=0.05,
        )
    finally:
        release.set()
    elapsed = time.monotonic() - started

    assert elapsed < 1.0
    assert result.degraded is True
    assert result.report_format == "json_summary"
    payload = json.loads(result.report)
    assert payload["degraded"] is True
    assert len([key for key in STAGE_KEYS if key in payload]) == 9


def test_acc125_termination_report_lists_trigger_basis_and_skipped_seven_stages(tmp_path):
    sample = build_sample(tmp_path, trend=trend_series(50, 40))
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    report = result.report

    assert result.termination is not None
    assert result.termination.kind == "trend_down"
    assert result.stages[-1].status is StageStatus.SKIPPED
    assert "触发值：趋势方向 down" in report
    assert "触发依据" in report
    assert "建议放弃" in report
    for label in ("类目穿透", "竞品分析", "评论分析", "关键词研究", "利润测算", "供应商寻源", "综合评分"):
        assert f"- {label}：跳过" in report
    score_section = report_section(report, "综合评分与建议")
    assert "阶段状态：跳过" in score_section
    assert "总分" not in score_section
    assert "等级" not in score_section
