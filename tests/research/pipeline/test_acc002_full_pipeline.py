"""T-209 / FR-003 ACC-002 九阶段顺序、完成状态与报告汇总。"""

from __future__ import annotations

from decimal import Decimal

from research.pipeline import STAGE_ORDER, StageKey, StageStatus, run_research_pipeline
from pipeline_support import (
    DEMAND_ASINS,
    KEYWORD,
    SITE,
    build_sample,
    report_section,
)

EXPECTED_LABELS = (
    "市场概览",
    "趋势分析",
    "类目穿透",
    "竞品分析",
    "评论分析",
    "关键词研究",
    "利润测算",
    "供应商寻源",
    "综合评分",
)


def test_acc002_nine_stages_in_fixed_order_and_all_completed(tmp_path):
    sample = build_sample(tmp_path)

    result = run_research_pipeline(KEYWORD, SITE, sample=sample)

    assert result.keyword == KEYWORD
    assert result.site == SITE
    assert [stage.key for stage in result.stages] == list(STAGE_ORDER)
    assert [stage.label for stage in result.stages] == list(EXPECTED_LABELS)
    assert [stage.order for stage in result.stages] == list(range(1, 10))
    assert all(stage.status is StageStatus.COMPLETED for stage in result.stages)
    assert all(stage.result is not None for stage in result.stages)
    assert all(stage.degradation_note is None for stage in result.stages)
    assert result.termination is None
    assert result.report_format == "markdown"
    assert result.degraded is False


def test_acc002_each_stage_uses_the_offline_sample_and_produces_typed_results(tmp_path):
    sample = build_sample(tmp_path)

    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = {stage.key: stage for stage in result.stages}

    market = stages[StageKey.MARKET_OVERVIEW].result
    assert market.total_product_count == 30
    assert market.brand_concentration == Decimal("0.6")
    assert market.confidence == "High"

    trend = stages[StageKey.TREND].result
    assert trend.direction == "stable"
    assert trend.available is True
    assert trend.ratio == Decimal("1.1")

    category = stages[StageKey.CATEGORY].result
    assert category.found is True
    assert category.tree

    competitors = stages[StageKey.COMPETITORS].result
    assert competitors.asins == DEMAND_ASINS
    assert [item.monthly_sales for item in competitors.competitors] == [
        800,
        1200,
        1800,
        2200,
        5000,
    ]

    reviews = stages[StageKey.REVIEWS].result
    assert reviews.asins == DEMAND_ASINS
    assert reviews.analyzed_review_count > 0
    assert reviews.confidence != "Low"

    keywords = stages[StageKey.KEYWORDS].result
    assert keywords.available is True
    assert keywords.confidence == "High"
    assert keywords.fallback_used is False

    profit = stages[StageKey.PROFIT].result
    assert profit.complete is True
    assert profit.profit_margin_percent == Decimal("30")

    suppliers = stages[StageKey.SUPPLIERS].result
    assert suppliers.available is True
    assert len(suppliers.suppliers) == 2
    assert suppliers.comparison_mode == "single_currency"
    assert suppliers.unified_currency == "USD"

    score = stages[StageKey.SCORE].result
    assert score.complete is True
    assert score.score_version == "selection_score_v1.0"
    assert score.overall_score == Decimal("73.5")
    assert score.grade == "B"
    assert score.recommendation == "go"


def test_acc002_generates_markdown_report_with_executive_summary_and_next_steps(tmp_path):
    sample = build_sample(tmp_path)

    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    report = result.report

    assert report_format_markdown(report)
    assert report.startswith("# ")
    assert "宠物饮水机" in report
    for title in (
        "执行摘要",
        "市场概览",
        "趋势分析",
        "竞品分析",
        "利润测算",
        "关键词策略",
        "评论洞察",
        "供应商信息",
        "综合评分与建议",
        "下一步行动建议",
    ):
        assert f"## {title}" in report
        assert f"## {title}" in report
        assert report_section(report, title).strip()

    summary = report_section(report, "执行摘要")
    assert "市场概览：完成" in summary
    assert "综合评分：完成" in summary

    next_steps = report_section(report, "下一步行动建议")
    assert "人工" in next_steps
    assert "不触发采购或投放" in next_steps


def report_format_markdown(report: str) -> bool:
    return isinstance(report, str) and bool(report.strip())
