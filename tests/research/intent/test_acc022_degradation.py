"""T-202 / FR-001 ACC-022 LLM 超时、非 JSON、非法意图均降级为 qna。

模拟三种失败均得到 intent=qna 且带降级标记，不抛出异常、不暴露堆栈与提示词。
"""

import threading
import time

import pytest

from research.intent import Intent, IntentCategory, classify_intent
from intent_support import RecordingLLM, json_text

RAW_INPUT = "分析宠物饮水机"


def test_q153_recursive_or_excessively_nested_response_degrades():
    cycle = {}
    cycle["loop"] = cycle
    for payload in ("[" * 2000 + "]" * 2000, {"intent": "profit", "additional_params": cycle}):
        result = classify_intent(RAW_INPUT, llm=lambda _: payload)
        assert result.intent is Intent.QNA and result.degraded
        assert result.keyword == RAW_INPUT
        assert not result.additional_params


def test_acc022_llm_timeout_exception_degrades_to_qna():
    def llm(prompt: str) -> str:
        raise TimeoutError("模型调用超时 INTERNAL_STACK_MARKER")

    result = classify_intent(RAW_INPUT, llm=llm)
    assert result.intent is Intent.QNA
    assert result.category is IntentCategory.QNA
    assert result.degraded is True
    assert result.degradation_reason == "llm_timeout"
    assert result.keyword == RAW_INPUT
    assert result.marketplace == "US"
    assert dict(result.additional_params) == {}
    rendered = f"{result!s} {result!r}"
    assert "Traceback" not in rendered
    assert "INTERNAL_STACK_MARKER" not in rendered
    assert "意图分类器" not in rendered
    assert "<user_input>" not in rendered


def test_acc022_slow_llm_call_is_cut_off_at_timeout():
    release = threading.Event()

    def llm(prompt: str) -> str:
        release.wait(5)
        return json_text(intent="profit")

    started = time.monotonic()
    try:
        result = classify_intent(RAW_INPUT, llm=llm, timeout=0.05)
    finally:
        release.set()
    elapsed = time.monotonic() - started
    assert elapsed < 1.0
    assert result.intent is Intent.QNA
    assert result.degraded is True
    assert result.degradation_reason == "llm_timeout"


@pytest.mark.parametrize(
    "raw",
    [
        "这不是 JSON",
        "",
        "   ",
        "```json\n{invalid\n```",
        "[1, 2]",
        "null",
        "123",
        None,
        123,
        b"{}",
    ],
)
def test_acc022_non_json_or_non_object_output_degrades_to_qna(raw):
    result = classify_intent(RAW_INPUT, llm=RecordingLLM(response=raw))
    assert result.intent is Intent.QNA
    assert result.category is IntentCategory.QNA
    assert result.degraded is True
    assert result.degradation_reason == "invalid_json"
    assert result.keyword == RAW_INPUT
    assert result.marketplace == "US"


@pytest.mark.parametrize(
    "payload",
    [
        {"intent": "tool_x", "keyword": "宠物饮水机"},
        {"intent": "unknown"},
        {"intent": ""},
        {"intent": None},
        {"intent": 1},
        {"keyword": "宠物饮水机"},
        {"intent": ["profit"]},
    ],
)
def test_acc022_intent_not_in_enum_or_missing_degrades_to_qna(payload):
    result = classify_intent(RAW_INPUT, llm=RecordingLLM(response=json_text(**payload)))
    assert result.intent is Intent.QNA
    assert result.category is IntentCategory.QNA
    assert result.degraded is True
    assert result.degradation_reason == "invalid_intent"
    assert result.keyword == RAW_INPUT
    assert result.marketplace == "US"
    assert dict(result.additional_params) == {}


def test_acc022_llm_runtime_error_degrades_without_leaking_message():
    secret_marker = "sk-test-secret-42"
    prompt_marker = "意图分类器"

    def llm(prompt: str) -> str:
        raise RuntimeError(f"{secret_marker} 内部异常 Traceback: {prompt_marker}")

    result = classify_intent(RAW_INPUT, llm=llm)
    assert result.intent is Intent.QNA
    assert result.degraded is True
    assert result.degradation_reason == "llm_error"
    rendered = f"{result!s} {result!r}"
    assert secret_marker not in rendered
    assert "Traceback" not in rendered
    assert prompt_marker not in rendered


def test_missing_llm_callable_degrades_as_unavailable():
    result = classify_intent(RAW_INPUT, llm=None)
    assert result.intent is Intent.QNA
    assert result.category is IntentCategory.QNA
    assert result.degraded is True
    assert result.degradation_reason == "llm_unavailable"
    assert result.keyword == RAW_INPUT


@pytest.mark.parametrize(
    "payload",
    [
        {"intent": "profit", "keyword": 123},
        {"intent": "profit", "marketplace": 123},
        {"intent": "profit", "additional_params": ["x"]},
        {"intent": "profit", "additional_params": "x"},
    ],
)
def test_malformed_field_types_degrade_instead_of_partial_result(payload):
    result = classify_intent(RAW_INPUT, llm=RecordingLLM(response=json_text(**payload)))
    assert result.intent is Intent.QNA
    assert result.degraded is True
    assert result.degradation_reason == "invalid_field"
    assert result.keyword == RAW_INPUT
