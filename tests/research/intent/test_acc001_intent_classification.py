"""T-202 / FR-001 ACC-001 意图分类结果与三类分流。

依据 specs/assets/FR-001.yaml 与 Q-003、Q-008：意图枚举固定 11 种，
无法识别归 qna，缺少关键词回退原始输入，未指定站点用配置默认站点 US。
"""

from dataclasses import FrozenInstanceError

import pytest

from research.config import load_config
from research.intent import Intent, IntentCategory, classify_intent
from intent_support import RecordingLLM, json_text

ELEVEN_INTENTS = {
    "full_pipeline",
    "market_overview",
    "trend",
    "competitor",
    "profit",
    "keyword",
    "review",
    "supplier",
    "category",
    "score",
    "qna",
}


def test_acc001_acceptance_cases_return_expected_intents_and_categories():
    responses = {
        "帮我分析宠物饮水机的市场机会": {
            "intent": "full_pipeline",
            "keyword": "宠物饮水机",
            "marketplace": "US",
        },
        "计算一下卖 $29.99 的利润": {
            "intent": "profit",
            "keyword": "宠物饮水机",
            "marketplace": "US",
            "additional_params": {"售价": "29.99", "币种": "USD"},
        },
        "找宠物饮水机的供应商": {
            "intent": "supplier",
            "keyword": "宠物饮水机",
            "marketplace": "US",
        },
        "宠物饮水机市场有多大": {
            "intent": "market_overview",
            "keyword": "宠物饮水机",
            "marketplace": "US",
        },
        "宠物饮水机行业前景怎么看": {
            "intent": "qna",
            "keyword": "宠物饮水机",
            "marketplace": "US",
        },
    }

    def responder(prompt: str) -> str:
        for text, payload in responses.items():
            if text in prompt:
                return json_text(**payload)
        raise AssertionError(f"未预期提示词：{prompt}")

    llm = RecordingLLM(responder)

    full = classify_intent("帮我分析宠物饮水机的市场机会", llm=llm)
    assert full.intent is Intent.FULL_PIPELINE
    assert full.intent.value == "full_pipeline"
    assert full.keyword == "宠物饮水机"
    assert full.marketplace == "US"
    assert full.degraded is False
    assert full.degradation_reason is None
    assert full.category is IntentCategory.FULL_PIPELINE
    assert dict(full.additional_params) == {}

    profit = classify_intent("计算一下卖 $29.99 的利润", llm=llm)
    assert profit.intent is Intent.PROFIT
    assert profit.keyword == "宠物饮水机"
    assert profit.marketplace == "US"
    assert profit.category is IntentCategory.SINGLE_TOOL
    assert profit.additional_params["售价"] == "29.99"
    assert profit.additional_params["币种"] == "USD"
    assert profit.degraded is False

    supplier = classify_intent("找宠物饮水机的供应商", llm=llm)
    assert supplier.intent is Intent.SUPPLIER
    assert supplier.category is IntentCategory.SINGLE_TOOL

    overview = classify_intent("宠物饮水机市场有多大", llm=llm)
    assert overview.intent is Intent.MARKET_OVERVIEW
    assert overview.category is IntentCategory.SINGLE_TOOL

    qna = classify_intent("宠物饮水机行业前景怎么看", llm=llm)
    assert qna.intent is Intent.QNA
    assert qna.category is IntentCategory.QNA
    assert qna.degraded is False

    assert len(llm.calls) == 5


def test_intent_enum_is_fixed_to_eleven_values():
    assert {item.value for item in Intent} == ELEVEN_INTENTS
    assert len(list(Intent)) == 11


@pytest.mark.parametrize("intent_value", sorted(ELEVEN_INTENTS))
def test_each_intent_is_recognized_and_mapped_to_three_way_category(intent_value):
    llm = RecordingLLM(
        response=json_text(intent=intent_value, keyword="宠物饮水机", marketplace="US")
    )
    result = classify_intent("帮我看看宠物饮水机", llm=llm)
    assert result.intent.value == intent_value
    assert result.degraded is False
    if intent_value == "full_pipeline":
        expected = IntentCategory.FULL_PIPELINE
    elif intent_value == "qna":
        expected = IntentCategory.QNA
    else:
        expected = IntentCategory.SINGLE_TOOL
    assert result.category is expected


def test_prompt_lists_all_eleven_intents_and_requests_json():
    llm = RecordingLLM(response=json_text(intent="profit"))
    classify_intent("计算一下卖 $29.99 的利润", llm=llm)
    assert len(llm.calls) == 1
    prompt = llm.calls[0]
    for value in ELEVEN_INTENTS:
        assert value in prompt
    assert "JSON" in prompt
    assert "计算一下卖 $29.99 的利润" in prompt


def test_additional_params_and_result_are_read_only():
    llm = RecordingLLM(
        response=json_text(
            intent="profit",
            keyword="宠物饮水机",
            marketplace="US",
            additional_params={
                "售价": "29.99",
                "标记": ["a", "b"],
                "明细": {"运费": "3.00"},
            },
        )
    )
    result = classify_intent("宠物饮水机的利润", llm=llm)
    assert result.additional_params["售价"] == "29.99"
    assert result.additional_params["标记"] == ("a", "b")
    assert result.additional_params["明细"]["运费"] == "3.00"
    with pytest.raises(TypeError):
        result.additional_params["售价"] = "1.00"  # type: ignore[index]
    with pytest.raises(TypeError):
        result.additional_params["明细"]["运费"] = "0"  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        result.intent = Intent.SUPPLIER  # type: ignore[misc]
    with pytest.raises(AttributeError):
        result.additional_params["标记"].append("c")  # type: ignore[union-attr]


def test_code_fenced_json_and_mapping_response_are_accepted():
    fenced = RecordingLLM(
        response='```json\n{"intent": "trend", "keyword": "宠物饮水机", "marketplace": "US"}\n```'
    )
    assert classify_intent("宠物饮水机趋势", llm=fenced).intent is Intent.TREND

    mapping = RecordingLLM(
        response={"intent": "review", "keyword": "宠物饮水机", "marketplace": "us"}
    )
    result = classify_intent("US 站点的宠物饮水机评论怎么样", llm=mapping)
    assert result.intent is Intent.REVIEW
    assert result.marketplace == "US"


def test_missing_marketplace_uses_configured_default_site():
    llm = RecordingLLM(
        response=json_text(intent="profit", keyword="宠物饮水机", marketplace="")
    )
    result = classify_intent("宠物饮水机的利润", llm=llm, config=load_config({}))
    assert result.marketplace == "US"

    llm_omitted = RecordingLLM(response=json_text(intent="profit", keyword="宠物饮水机"))
    assert classify_intent("宠物饮水机的利润", llm=llm_omitted).marketplace == "US"
