"""T-209 / FR-013 ACC-007 Markdown 报告十章、结论四列与趋势如实描述。"""

from __future__ import annotations

from research.pipeline import run_research_pipeline
from pipeline_support import (
    KEYWORD,
    SITE,
    build_sample,
    report_section,
    table_rows,
)

CHAPTERS = (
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
)

REQUIRED_COLUMNS = ("来源", "证据", "置信度", "数据更新时间")
CAUSAL_TERMS = ("因为", "由于", "导致", "预计", "必将", "说明市场", "将会")


def test_acc007_report_has_exactly_ten_chapter_headings_in_order(tmp_path):
    sample = build_sample(tmp_path)
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    report = result.report

    positions = []
    for title in CHAPTERS:
        marker = f"## {title}"
        assert marker in report
        positions.append(report.index(marker))
    assert positions == sorted(positions)
    chapter_headings = [
        line for line in report.splitlines() if line.startswith("## ")
    ]
    assert chapter_headings == [f"## {title}" for title in CHAPTERS]


def test_acc007_every_chapter_conclusion_table_has_source_evidence_confidence_updated(tmp_path):
    sample = build_sample(tmp_path)
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    report = result.report

    for title in CHAPTERS:
        section = report_section(report, title)
        assert "| 结论 | 来源 | 证据 | 置信度 | 数据更新时间 |" in section
        rows = table_rows(section)
        assert rows, f"章节 {title} 缺少结论行"
        for row in rows:
            assert len(row) >= 5, row
            for cell in row:
                assert cell.strip(), row
            for column_index in range(1, 5):
                assert row[column_index].strip(), row


def test_acc007_trend_chapter_is_factual_and_has_no_causal_assertion(tmp_path):
    sample = build_sample(tmp_path)
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    trend_section = report_section(result.report, "趋势分析")

    assert "stable" in trend_section
    assert "2025-01" in trend_section
    assert "方向" in trend_section
    assert "峰值月份" in trend_section
    for term in CAUSAL_TERMS:
        assert term not in trend_section


def test_acc007_missing_data_is_retained_with_low_confidence_not_removed(tmp_path):
    from pipeline_support import (
        empty_competitor_payload,
        empty_preset_payload,
        empty_reviews_payload,
        missing_margin,
        unavailable_market_sample,
        unavailable_suggestions_payload,
        unavailable_trend_series,
        sourcing_request,
    )
    from research.pipeline import PipelineSample, SourcingRequest
    from pathlib import Path

    sample = PipelineSample(
        market=unavailable_market_sample(),
        trend=unavailable_trend_series(),
        trend_start_month="2024-01",
        trend_end_month="2025-12",
        competitor_path=_write(tmp_path, "competitors.json", empty_competitor_payload()),
        reviews_path=_write(tmp_path, "reviews.json", empty_reviews_payload()),
        suggestions_path=_write(tmp_path, "suggestions.json", unavailable_suggestions_payload()),
        preset_path=_write(tmp_path, "preset.json", empty_preset_payload()),
        margin=missing_margin(),
        sourcing=sourcing_request(product_name="无样本产品"),
        stage_updated_at={},
    )
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    report = result.report
    chapter_headings = [line for line in report.splitlines() if line.startswith("## ")]
    assert chapter_headings == [f"## {title}" for title in CHAPTERS]
    for title in ("市场概览", "趋势分析", "竞品分析", "评论洞察", "关键词策略", "供应商信息"):
        section = report_section(report, title)
        assert "数据缺失" in section or "缺失" in section or "不可获取" in section or "不可用" in section
        rows = table_rows(section)
        assert rows
        assert any(row[3] == "Low" for row in rows)
    profit_section = report_section(report, "利润测算")
    assert "请求补充信息" in profit_section
    assert "29.99" not in report
    assert "8.50" not in report


def _write(directory, name, payload):
    from pipeline_support import write_json
    from pathlib import Path

    return write_json(Path(directory), name, payload)
