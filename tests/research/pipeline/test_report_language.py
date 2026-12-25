import json
from functools import partial

import pytest

from research.pipeline import run_research_pipeline
from research.tools import route_request
from pipeline_support import KEYWORD, SITE, build_sample, low_margin_24_99, missing_margin, trend_series


@pytest.mark.parametrize("question,params,language", [
    ("Research pet fountains", {}, "en"),
    ("请调研 pet fountains", {}, "zh"),
    ("调研饮水机", {"language": "en"}, "en"),
])
def test_real_route_to_pipeline(tmp_path, question, params, language):
    routed = route_request(
        dict(intent="full_pipeline", keyword=KEYWORD, marketplace=SITE,
             additional_params=params), raw_input=question,
        pipeline=partial(run_research_pipeline, sample=build_sample(tmp_path)),
    )
    assert not routed.degraded
    assert routed.data["language"] == routed.raw_result.language == language
    report = routed.raw_result.report
    assert report.count("## ") == 10
    assert KEYWORD in report
    if language == "en":
        assert report.count("| Conclusion | Source | Evidence | Confidence | Data updated |") == 10
        assert "Peak months" in report and "Net profit" in report
        assert "Executive summary" in report and "Next steps" in report
        assert "综合评分" not in report
    else:
        assert "执行摘要" in report and "下一步行动建议" in report


@pytest.mark.parametrize("language", ["zh", "en"])
def test_missing_and_terminated(tmp_path, language):
    missing = run_research_pipeline(KEYWORD, SITE, language=language,
                                    sample=build_sample(tmp_path, margin=missing_margin()))
    assert ("Missing" if language == "en" else "补充") in missing.report
    assert "Low" in missing.report
    stop = run_research_pipeline(KEYWORD, SITE, language=language,
                                 sample=build_sample(tmp_path, trend=trend_series(100, 20)))
    assert stop.termination.trigger_value in stop.report
    assert stop.termination.basis in stop.report
    assert ("Recommend abandoning" if language == "en" else "建议放弃") in stop.report
    assert stop.report.count("skipped" if language == "en" else "跳过") >= 7
    assert "Overall score:" not in stop.report


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("timeout", [True, False])
def test_offline_fallback_preserves_stage_evidence(tmp_path, language, timeout):
    seen = []

    def generate(ctx):
        seen.append(ctx.to_dict()["language"])
        if timeout:
            raise TimeoutError
        return " "

    result = run_research_pipeline(KEYWORD, SITE, language=language,
                                   sample=build_sample(tmp_path), report_generator=generate)
    assert seen == [language]
    payload = json.loads(result.report)
    assert payload["language"] == language and payload["degraded"]
    assert ("failed" in payload["degradation_reason"]) == (language == "en")
    details = payload["score"]["result"]["score_breakdown"]["supply_chain"]["details"]
    assert details["external_pending_review"] == 2
    assert len(result.stages) == 9
    for stage in result.stages:
        assert payload[stage.key.value]["result"] == stage.to_dict()["result"]



def test_default_language_and_profit_stop(tmp_path):
    sample = build_sample(tmp_path, margin=low_margin_24_99())
    default = run_research_pipeline(KEYWORD, SITE, sample=sample)
    assert default.language == "zh" and "建议调整定价" in default.report
    english = run_research_pipeline(KEYWORD, SITE, sample=sample, language="en-US")
    assert "24.99%" in english.report and "Adjust pricing" in english.report
    assert english.termination == default.termination
    assert "Overall score:" not in english.report
