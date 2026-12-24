"""T-202 / FR-014 ACC-009 通用问答返回回答文本且语言跟随用户。"""

import dataclasses

from research.intent import GeneralAnswer, answer_general_question
from intent_support import RecordingLLM


def test_acc009_chinese_question_returns_non_empty_text_without_tool_fields():
    llm = RecordingLLM(response="选择利基市场时，应综合评估需求、竞争、利润空间与供应链。")
    answer = answer_general_question("宠物饮水机行业前景怎么看", llm=llm)
    assert isinstance(answer, GeneralAnswer)
    assert answer.available is True
    assert answer.text == "选择利基市场时，应综合评估需求、竞争、利润空间与供应链。"
    assert answer.text.strip()
    assert {field.name for field in dataclasses.fields(GeneralAnswer)} == {
        "text",
        "available",
    }
    assert set(dataclasses.asdict(answer)) == {"text", "available"}
    for attr in (
        "intent",
        "keyword",
        "marketplace",
        "additional_params",
        "fba_fees",
        "net_profit",
        "profit_rate",
    ):
        assert not hasattr(answer, attr)
    assert len(llm.calls) == 1
    assert "宠物饮水机行业前景怎么看" in llm.calls[0]


def test_acc009_english_question_gets_english_answer():
    def responder(prompt: str) -> str:
        assert "English" in prompt
        assert "What should I consider when choosing a niche" in prompt
        return "Consider demand, competition, margin, and supply chain before choosing a niche."

    answer = answer_general_question(
        "What should I consider when choosing a niche", llm=RecordingLLM(responder)
    )
    assert answer.available is True
    assert answer.text == (
        "Consider demand, competition, margin, and supply chain before choosing a niche."
    )
    assert "Consider" in answer.text


def test_acc009_chinese_question_prompts_chinese_answer():
    def responder(prompt: str) -> str:
        assert "中文" in prompt
        return "选品时要看需求、竞争和利润。"

    answer = answer_general_question("宠物饮水机怎么选？", llm=RecordingLLM(responder))
    assert answer.available is True
    assert answer.text == "选品时要看需求、竞争和利润。"


def test_language_follows_question_for_both_languages():
    def chinese_llm(prompt: str) -> str:
        return "中文回答" if "中文" in prompt else "不是中文"

    zh = answer_general_question("行业前景", llm=RecordingLLM(chinese_llm))
    assert zh.text == "中文回答"

    def english_llm(prompt: str) -> str:
        return "English answer" if "English" in prompt else "not english"

    en = answer_general_question("What is the outlook", llm=RecordingLLM(english_llm))
    assert en.text == "English answer"
