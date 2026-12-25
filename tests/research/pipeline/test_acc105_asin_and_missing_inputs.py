"""T-209 / FR-003 ACC-105 竞品 ASIN 复用与缺失售价成本请求补充（Q-018）。"""

from __future__ import annotations

from dataclasses import replace

from research.competition import analyze_competitors, analyze_reviews
from research.margin import MarginStatus
from research.pipeline import (
    DEFAULT_PIPELINE_TOOLS,
    StageKey,
    StageStatus,
    run_research_pipeline,
)
from pipeline_support import (
    KEYWORD,
    SITE,
    build_sample,
    competitor_payload,
    example_margin_below_target,
    missing_margin,
    report_section,
    reviews_payload,
)


def _sample_for_asin_reuse(tmp_path, *, margin=None):
    asins = ("B0A", "B0B")
    return build_sample(
        tmp_path,
        margin=margin if margin is not None else missing_margin(),
        competitor_data=competitor_payload(asins, (500, 1000)),
        review_data=reviews_payload(asins),
    )


def test_acc105_reviews_receive_competitor_asins_without_refetch(tmp_path):
    sample = _sample_for_asin_reuse(tmp_path)
    captured: dict[str, object] = {"competitor_calls": 0, "review_calls": 0}

    def spy_competitors(*args, **kwargs):
        captured["competitor_calls"] = int(captured["competitor_calls"]) + 1
        return analyze_competitors(*args, **kwargs)

    def spy_reviews(asins, site, max_reviews, **kwargs):
        captured["review_calls"] = int(captured["review_calls"]) + 1
        if isinstance(asins, str):
            captured["review_asins"] = (asins,)
        else:
            captured["review_asins"] = tuple(asins)
        return analyze_reviews(asins, site, max_reviews, **kwargs)

    tools = replace(
        DEFAULT_PIPELINE_TOOLS,
        competitors=spy_competitors,
        reviews=spy_reviews,
    )
    result = run_research_pipeline(KEYWORD, SITE, sample=sample, tools=tools)
    stages = {stage.key: stage for stage in result.stages}

    competitor_result = stages[StageKey.COMPETITORS].result
    review_result = stages[StageKey.REVIEWS].result
    assert competitor_result.asins == ("B0A", "B0B")
    assert captured["competitor_calls"] == 1
    assert captured["review_calls"] == 1
    assert captured["review_asins"] == ("B0A", "B0B")
    assert review_result.asins == ("B0A", "B0B")
    assert stages[StageKey.REVIEWS].status is StageStatus.COMPLETED


def test_acc105_missing_price_and_cost_requests_supplement_not_default_termination(tmp_path):
    sample = _sample_for_asin_reuse(tmp_path)
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = {stage.key: stage for stage in result.stages}

    profit = stages[StageKey.PROFIT]
    assert profit.status is StageStatus.COMPLETED
    assert profit.result.status is MarginStatus.NEEDS_INPUT
    assert profit.result.supplement_request is not None
    assert "售价" in profit.result.supplement_request
    assert "成本" in profit.result.supplement_request
    assert profit.result.example_only is False
    assert profit.result.profit_margin_percent is None

    assert result.termination is None
    assert "建议放弃" not in result.report
    assert "建议调整定价或放弃" not in result.report

    report = result.report
    assert "请求补充信息" in report
    assert "请补充" in report
    assert "29.99" not in report
    assert "8.50" not in report

    score_section = report_section(report, "综合评分与建议")
    assert "73.5" not in score_section
    assert "等级" not in score_section
    assert "go" not in score_section
    score = stages[StageKey.SCORE].result
    assert score.overall_score is None
    assert score.grade is None
    assert score.recommendation is None
    assert "profit" in score.missing_dimensions

    # 未因缺售价/成本提前终止：后续阶段仍执行。
    assert stages[StageKey.SUPPLIERS].status is StageStatus.COMPLETED
    assert stages[StageKey.SCORE].status is StageStatus.COMPLETED


def test_q018_missing_price_only_and_cost_only_each_request_supplement(tmp_path):
    cases = (
        ({"price": None, "cost": "12"}, "售价"),
        ({"price": "40", "cost": None}, "成本"),
    )
    for index, (values, expected_label) in enumerate(cases):
        directory = tmp_path / f"case-{index}"
        directory.mkdir()
        sample = build_sample(directory, margin=missing_margin(**values))
        result = run_research_pipeline(KEYWORD, SITE, sample=sample)
        profit = next(
            stage.result for stage in result.stages if stage.key is StageKey.PROFIT
        )
        assert profit.status is MarginStatus.NEEDS_INPUT
        assert expected_label in profit.supplement_request
        assert result.termination is None
        assert "29.99" not in result.report
        assert "8.50" not in result.report


def test_q018_explicit_example_mode_is_labeled_and_never_triggers_real_termination(tmp_path):
    sample = build_sample(tmp_path, margin=example_margin_below_target())
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = {stage.key: stage for stage in result.stages}

    profit = stages[StageKey.PROFIT].result
    assert profit.example_only is True
    assert profit.complete is True
    assert profit.profit_margin_percent < 25
    assert any("示例测算" in note for note in profit.annotations)
    assert any("假设" in note for note in profit.annotations)

    assert result.termination is None
    assert stages[StageKey.SUPPLIERS].status is StageStatus.COMPLETED
    assert stages[StageKey.SCORE].status is StageStatus.COMPLETED
    assert "示例测算" in result.report
    assert "假设" in result.report

    score = stages[StageKey.SCORE].result
    assert score.overall_score is None
    assert score.grade is None
    assert score.recommendation is None
    assert "profit" in score.missing_dimensions
    assert "示例" in score.missing_reasons["profit"]
