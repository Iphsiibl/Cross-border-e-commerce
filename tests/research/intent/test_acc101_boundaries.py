"""T-202 / FR-001 ACC-101 缺关键词、站点边界与输入边界。"""

import pytest

from research.config import ConfigError, load_config
from research.intent import Intent, IntentInputError, classify_intent
from intent_support import RecordingLLM, json_text


def test_acc101_unmentioned_category_keeps_raw_input_as_keyword_and_qna():
    llm = RecordingLLM(response=json_text(intent="qna", keyword=None, marketplace=None))
    text = "最近有什么好做的产品"
    result = classify_intent(text, llm=llm)
    assert result.intent is Intent.QNA
    assert result.keyword == text
    assert result.marketplace == "US"
    assert result.degraded is False


def test_acc101_us_site_review_extracts_keyword_and_marketplace():
    llm = RecordingLLM(
        response=json_text(intent="review", keyword="宠物饮水机", marketplace="US")
    )
    result = classify_intent("US 站点的宠物饮水机评论怎么样", llm=llm)
    assert result.intent is Intent.REVIEW
    assert result.marketplace == "US"
    assert result.keyword == "宠物饮水机"
    assert result.degraded is False


@pytest.mark.parametrize("raw", ["", "   ", "\t\n", "\u3000  "])
def test_acc101_blank_input_is_qna_with_raw_keyword_and_skips_llm(raw):
    llm = RecordingLLM(response=json_text(intent="profit", keyword="宠物饮水机"))
    result = classify_intent(raw, llm=llm)
    assert result.intent is Intent.QNA
    assert result.keyword == raw
    assert result.marketplace == "US"
    assert result.degraded is True
    assert result.degradation_reason == "empty_input"
    assert llm.calls == []


@pytest.mark.parametrize("keyword", ["", "   ", None])
def test_missing_or_blank_keyword_falls_back_to_raw_input(keyword):
    llm = RecordingLLM(
        response=json_text(intent="profit", keyword=keyword, marketplace="US")
    )
    raw = "  帮我算利润  "
    result = classify_intent(raw, llm=llm)
    assert result.intent is Intent.PROFIT
    assert result.keyword == raw
    assert result.degraded is False


def test_extracted_keyword_is_stripped():
    llm = RecordingLLM(
        response=json_text(intent="supplier", keyword="  宠物饮水机 ", marketplace="US")
    )
    result = classify_intent("找宠物饮水机的供应商", llm=llm)
    assert result.keyword == "宠物饮水机"


@pytest.mark.parametrize("site", ["UK", "DE", "JP", "CA"])
def test_unsupported_marketplace_is_rejected_before_execution(site):
    llm = RecordingLLM(
        response=json_text(intent="review", keyword="宠物饮水机", marketplace=site)
    )
    with pytest.raises(ConfigError) as excinfo:
        classify_intent(f"{site} 站点的宠物饮水机评论怎么样", llm=llm)
    message = str(excinfo.value)
    assert site in message
    assert "US" in message
    assert "Traceback" not in message


@pytest.mark.parametrize("bad", [None, 123, ["x"], {"text": "x"}])
def test_non_text_input_is_rejected_with_readable_error(bad):
    llm = RecordingLLM(response=json_text(intent="qna"))
    with pytest.raises(IntentInputError) as excinfo:
        classify_intent(bad, llm=llm)
    assert "文本" in str(excinfo.value)
    assert llm.calls == []


@pytest.mark.parametrize("bad_timeout", [0, -1, float("nan"), float("inf"), True, "5", None])
def test_invalid_timeout_is_rejected(bad_timeout):
    llm = RecordingLLM(response=json_text(intent="qna"))
    with pytest.raises(IntentInputError):
        classify_intent("分析宠物饮水机", llm=llm, timeout=bad_timeout)
    assert llm.calls == []


def test_non_callable_llm_is_rejected():
    with pytest.raises(IntentInputError):
        classify_intent("分析宠物饮水机", llm="not-a-callable")


def test_default_site_comes_from_research_config():
    config = load_config({"RESEARCH_SITE": "us"})
    llm = RecordingLLM(response=json_text(intent="profit", keyword="宠物饮水机"))
    result = classify_intent("宠物饮水机的利润", llm=llm, config=config)
    assert result.marketplace == "US"
