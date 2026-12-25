"""T-209 / FR-003 ACC-138 九阶段联验 selection_score_v1.0：73.5、B、go 与缺项/终止边界。"""

from __future__ import annotations

from decimal import Decimal

from research.pipeline import StageKey, StageStatus, run_research_pipeline
from pipeline_support import (
    KEYWORD,
    SITE,
    build_sample,
    low_margin_24_99,
    report_section,
    trend_series,
    unavailable_trend_series,
)


def test_acc138_nine_stage_raw_data_yields_selection_score_v1_73_5_b_go(tmp_path):
    sample = build_sample(tmp_path)

    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = {stage.key: stage for stage in result.stages}
    score = stages[StageKey.SCORE].result

    assert score.score_version == "selection_score_v1.0"
    assert score.overall_score == Decimal("73.5")
    assert score.grade == "B"
    assert score.recommendation == "go"
    assert score.complete is True
    assert score.missing_dimensions == ()
    assert score.score_breakdown == {
        "demand": Decimal("90"),
        "trend": Decimal("70"),
        "competition": Decimal("60"),
        "profit": Decimal("80"),
        "supply_chain": Decimal("50"),
    }
    assert score.raw_values == {
        "demand": Decimal("1800"),
        "trend": Decimal("1.1"),
        "competition": Decimal("0.6"),
        "profit": Decimal("5"),
        "supply_chain": Decimal("2"),
    }

    report = result.report
    assert "selection_score_v1.0" in report
    assert "73.5" in report
    assert "等级 B" in report
    assert "推荐动作 go" in report
    for label, value in (
        ("市场需求", "90"),
        ("趋势", "70"),
        ("竞争", "60"),
        ("利润", "80"),
        ("供应链", "50"),
    ):
        assert label in report
        assert value in report


def test_acc138_trend_source_unavailable_stable_fallback_yields_no_overall_recommendation(tmp_path):
    sample = build_sample(tmp_path, trend=unavailable_trend_series())

    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = {stage.key: stage for stage in result.stages}

    assert result.termination is None
    trend = stages[StageKey.TREND].result
    assert trend.direction == "stable"
    assert trend.available is False
    assert trend.confidence == "Low"

    score = stages[StageKey.SCORE].result
    assert score.overall_score is None
    assert score.grade is None
    assert score.recommendation is None
    assert score.complete is False
    assert "trend" in score.missing_dimensions
    assert "trend" in score.missing_reasons
    assert score.score_breakdown["trend"] is None
    assert score.score_breakdown["demand"] == Decimal("90")

    report = result.report
    score_section = report_section(report, "综合评分与建议")
    assert "73.5" not in score_section
    assert "等级" not in score_section
    assert "go" not in score_section
    assert "缺项" in score_section or "缺失" in score_section
    assert "趋势" in score_section


def test_acc138_stable_low_fallback_flag_is_not_a_valid_trend_score(tmp_path):
    sample = build_sample(
        tmp_path,
        trend=type(unavailable_trend_series())(
            points=trend_series(50, 60).points,
            available=True,
            confidence="Low",
            direction="stable",
            fallback=True,
        ),
    )
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = {stage.key: stage for stage in result.stages}

    assert result.termination is None
    assert stages[StageKey.TREND].result.available is False
    score = stages[StageKey.SCORE].result
    assert score.overall_score is None
    assert score.grade is None
    assert score.recommendation is None
    assert "trend" in score.missing_dimensions


def test_acc138_down_trend_and_margin_24_99_still_terminate(tmp_path):
    down_sample = build_sample(tmp_path / "down", trend=trend_series(50, 40))
    down = run_research_pipeline(KEYWORD, SITE, sample=down_sample)
    assert down.termination is not None
    assert down.termination.kind == "trend_down"
    assert down.stages[1].status is StageStatus.COMPLETED
    assert all(stage.status is StageStatus.SKIPPED for stage in down.stages[2:])

    margin_sample = build_sample(tmp_path / "margin", margin=low_margin_24_99())
    margin = run_research_pipeline(KEYWORD, SITE, sample=margin_sample)
    assert margin.termination is not None
    assert margin.termination.kind == "profit_below_target"
    assert margin.termination.trigger_value == "24.99%"
    assert margin.stages[6].result.profit_margin_percent == Decimal("24.99")
    assert margin.stages[7].status is StageStatus.SKIPPED
    assert margin.stages[8].status is StageStatus.SKIPPED
