"""T-209 / FR-003、FR-013 提前终止：趋势下行（ACC-103、125）与利润不达标（ACC-104）。"""

from __future__ import annotations

from decimal import Decimal

from research.config import ConfigError
from research.pipeline import StageKey, StageStatus, run_research_pipeline
from pipeline_support import (
    KEYWORD,
    SITE,
    build_sample,
    low_margin_24_99,
    margin_exact_25,
    report_section,
    trend_series,
)

SKIPPED_AFTER_TREND = (
    "类目穿透",
    "竞品分析",
    "评论分析",
    "关键词研究",
    "利润测算",
    "供应商寻源",
    "综合评分",
)


def _stages(result):
    return {stage.key: stage for stage in result.stages}


def test_acc103_trend_down_terminates_after_trend_and_marks_remaining_seven_skipped(tmp_path):
    sample = build_sample(tmp_path, trend=trend_series(50, 40))

    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = _stages(result)

    assert stages[StageKey.MARKET_OVERVIEW].status is StageStatus.COMPLETED
    assert stages[StageKey.TREND].status is StageStatus.COMPLETED
    assert stages[StageKey.TREND].result.direction == "down"
    assert stages[StageKey.TREND].result.ratio == Decimal("0.8")

    for label in SKIPPED_AFTER_TREND:
        stage = next(item for item in result.stages if item.label == label)
        assert stage.status is StageStatus.SKIPPED
        assert stage.result is None

    assert result.termination is not None
    assert result.termination.kind == "trend_down"
    assert result.termination.stage_key is StageKey.TREND
    assert result.termination.trigger_value == "down"
    assert "建议放弃" in result.termination.suggestion
    assert "0.9" in result.termination.basis
    assert stages[StageKey.SCORE].result is None


def test_acc125_trend_termination_report_lists_trigger_basis_skipped_and_no_score_grade(tmp_path):
    sample = build_sample(tmp_path, trend=trend_series(50, 40))
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    report = result.report

    assert result.report_format == "markdown"
    assert "触发值" in report
    assert "趋势方向 down" in report
    assert "触发依据" in report
    assert "建议放弃" in report

    for label in SKIPPED_AFTER_TREND:
        assert f"- {label}：跳过" in report

    score_section = report_section(report, "综合评分与建议")
    assert "阶段状态：跳过" in score_section
    assert "总分" not in score_section
    assert "等级" not in score_section
    assert "73.5" not in score_section
    assert "go" not in score_section


def test_acc104_margin_24_99_terminates_after_profit_with_threshold_source(tmp_path):
    sample = build_sample(tmp_path, margin=low_margin_24_99())

    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = _stages(result)

    profit = stages[StageKey.PROFIT]
    assert profit.status is StageStatus.COMPLETED
    assert profit.result.complete is True
    assert profit.result.profit_margin_percent == Decimal("24.99")
    assert profit.result.example_only is False

    assert stages[StageKey.SUPPLIERS].status is StageStatus.SKIPPED
    assert stages[StageKey.SCORE].status is StageStatus.SKIPPED
    assert result.termination is not None
    assert result.termination.kind == "profit_below_target"
    assert result.termination.stage_key is StageKey.PROFIT
    assert result.termination.trigger_value == "24.99%"
    assert "建议调整定价或放弃" in result.termination.suggestion
    assert result.termination.threshold_source is not None
    assert "25" in result.termination.threshold_source
    assert "RESEARCH_TARGET_MARGIN" in result.termination.threshold_source

    report = result.report
    assert "触发值：24.99%" in report
    assert "阈值来源" in report
    assert "25%" in report
    assert "建议调整定价或放弃" in report
    assert "- 供应商寻源：跳过" in report
    assert "- 综合评分：跳过" in report
    score_section = report_section(report, "综合评分与建议")
    assert "总分" not in score_section
    assert "等级" not in score_section


def test_q017_margin_equal_to_target_does_not_trigger_early_termination(tmp_path):
    sample = build_sample(tmp_path, margin=margin_exact_25())
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = _stages(result)

    assert stages[StageKey.PROFIT].result.profit_margin_percent == Decimal("25")
    assert result.termination is None
    assert stages[StageKey.SUPPLIERS].status is StageStatus.COMPLETED
    assert stages[StageKey.SCORE].status is StageStatus.COMPLETED


def test_q017_configured_target_margin_uses_unrounded_comparison(tmp_path, monkeypatch):
    sample = build_sample(tmp_path)  # 利润率 30%
    monkeypatch.setenv("RESEARCH_TARGET_MARGIN", "30")
    at_target = run_research_pipeline(KEYWORD, SITE, sample=sample)
    assert at_target.termination is None

    monkeypatch.setenv("RESEARCH_TARGET_MARGIN", "30.01")
    below_target = run_research_pipeline(KEYWORD, SITE, sample=sample)
    assert below_target.termination is not None
    assert below_target.termination.kind == "profit_below_target"
    assert below_target.termination.trigger_value == "30.00%"
    assert "30.01" in below_target.termination.threshold_source


def test_q008_invalid_site_rejected_before_pipeline_executes(tmp_path):
    sample = build_sample(tmp_path)
    try:
        run_research_pipeline(KEYWORD, "UK", sample=sample)
    except ConfigError as exc:
        assert "US" in str(exc)
    else:  # pragma: no cover - 不应到达
        raise AssertionError("站点 UK 应在执行前被拒绝")
