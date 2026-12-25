"""T-209 / Q-008、Q-016、Q-017、FR-003 边界：配置、密钥、输入校验与最终状态。"""

from __future__ import annotations

import json

import pytest

from research.config import ConfigError
from research.pipeline import (
    PipelineError,
    PipelineInputError,
    PipelineSample,
    StageKey,
    StageStatus,
    run_research_pipeline,
)
from pipeline_support import KEYWORD, SITE, build_sample


def test_q008_secret_is_read_only_from_env_and_never_in_outputs(tmp_path, monkeypatch):
    secret = "sk-pipeline-secret-9f3a7c"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    monkeypatch.setenv("RESEARCH_TARGET_MARGIN", "25")
    sample = build_sample(tmp_path)

    result = run_research_pipeline(KEYWORD, None, sample=sample)
    assert result.site == "US"

    blobs = [
        result.report,
        repr(result),
        str(result),
        json.dumps(result.to_dict(), ensure_ascii=False, default=str),
    ]
    for stage in result.stages:
        blobs.append(repr(stage))
        blobs.append(str(stage))
    for text in blobs:
        assert secret not in text
        assert "sk-pipeline" not in text

    degraded = run_research_pipeline(
        KEYWORD,
        SITE,
        sample=sample,
        report_generator=lambda context: (_ for _ in ()).throw(RuntimeError(secret)),
    )
    assert degraded.degraded is True
    assert secret not in degraded.report
    assert "Traceback" not in degraded.report


def test_q008_invalid_config_or_site_rejected_before_stage_execution(tmp_path, monkeypatch):
    sample = build_sample(tmp_path)
    with pytest.raises(ConfigError):
        run_research_pipeline(KEYWORD, "UK", sample=sample)

    monkeypatch.setenv("RESEARCH_TARGET_MARGIN", "101")
    with pytest.raises(ConfigError):
        run_research_pipeline(KEYWORD, SITE, sample=sample)


def test_pipeline_validates_keyword_and_sample_inputs(tmp_path):
    sample = build_sample(tmp_path)
    for bad_keyword in ("", "   ", None, 123):
        with pytest.raises(PipelineInputError):
            run_research_pipeline(bad_keyword, SITE, sample=sample)

    with pytest.raises(PipelineInputError):
        run_research_pipeline(KEYWORD, SITE, sample="not-a-sample")  # type: ignore[arg-type]

    with pytest.raises(PipelineInputError):
        run_research_pipeline(
            KEYWORD, SITE, sample=sample, report_timeout=0
        )


def test_pipeline_error_hierarchy_is_readable():
    assert issubclass(PipelineInputError, PipelineError)
    assert issubclass(PipelineError, ValueError)


def test_default_empty_sample_degrades_gracefully_without_termination():
    result = run_research_pipeline(KEYWORD, SITE, sample=PipelineSample())
    assert len(result.stages) == 9
    assert result.termination is None
    stages = {stage.key: stage for stage in result.stages}
    assert stages[StageKey.MARKET_OVERVIEW].status is StageStatus.COMPLETED
    assert stages[StageKey.TREND].status is StageStatus.COMPLETED
    assert stages[StageKey.TREND].result.direction == "stable"
    assert stages[StageKey.TREND].result.available is False
    assert stages[StageKey.PROFIT].status is StageStatus.COMPLETED
    assert stages[StageKey.PROFIT].result.supplement_request is not None
    assert stages[StageKey.SCORE].result.overall_score is None
    assert "29.99" not in result.report
    assert "8.50" not in result.report


def test_successful_query_with_no_matching_supplier_scores_zero_not_missing(tmp_path):
    from pipeline_support import build_sample, sourcing_request
    from research.sourcing import PriceRange

    sample = build_sample(
        tmp_path,
        sourcing=sourcing_request(price_range=PriceRange("0", "0.01", "USD")),
    )
    result = run_research_pipeline(KEYWORD, SITE, sample=sample)
    stages = {stage.key: stage for stage in result.stages}
    suppliers = stages[StageKey.SUPPLIERS].result
    assert suppliers.empty is True
    assert suppliers.message
    score = stages[StageKey.SCORE].result
    assert score.score_breakdown["supply_chain"] == 0
    assert "supply_chain" not in score.missing_dimensions


def test_competing_aliases_pass_through_to_scoring(tmp_path):
    from research.pipeline import PipelineSample

    sample = build_sample(tmp_path)
    # 显式别名映射不改当前 60% 结果，但确认不会因映射输入报错。
    aliased = PipelineSample(
        market=sample.market,
        trend=sample.trend,
        trend_start_month=sample.trend_start_month,
        trend_end_month=sample.trend_end_month,
        trend_data_updated_at=sample.trend_data_updated_at,
        competitor_path=sample.competitor_path,
        max_reviews=sample.max_reviews,
        reviews_path=sample.reviews_path,
        max_keywords=sample.max_keywords,
        suggestions_path=sample.suggestions_path,
        preset_path=sample.preset_path,
        margin=sample.margin,
        sourcing=sample.sourcing,
        competition_aliases={"nonexistent": "solo0"},
        stage_updated_at=sample.stage_updated_at,
    )
    result = run_research_pipeline(KEYWORD, SITE, sample=aliased)
    score = next(stage.result for stage in result.stages if stage.key is StageKey.SCORE)
    assert score.overall_score is not None
