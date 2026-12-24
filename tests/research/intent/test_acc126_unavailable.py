"""T-202 / FR-014 ACC-126 LLM 不可用时返回可读提示且不编造、不泄露。"""

import threading
import time

import pytest

from research.intent import (
    GENERAL_ANSWER_UNAVAILABLE_NOTICE,
    IntentInputError,
    answer_general_question,
)
from intent_support import RecordingLLM

NOTICE = "问答服务暂不可用"


def assert_unavailable(answer):
    assert answer.available is False
    assert answer.text == NOTICE
    assert GENERAL_ANSWER_UNAVAILABLE_NOTICE == NOTICE


def test_acc126_timeout_exception_returns_notice():
    def llm(prompt: str) -> str:
        raise TimeoutError("内部超时详情")

    answer = answer_general_question("宠物饮水机行业前景怎么看", llm=llm)
    assert_unavailable(answer)
    rendered = f"{answer!s} {answer!r}"
    assert "内部超时详情" not in rendered
    assert "Traceback" not in rendered


def test_acc126_slow_llm_call_returns_notice_within_timeout():
    release = threading.Event()

    def llm(prompt: str) -> str:
        release.wait(5)
        return "迟到的回答"

    started = time.monotonic()
    try:
        answer = answer_general_question(
            "宠物饮水机行业前景怎么看", llm=llm, timeout=0.05
        )
    finally:
        release.set()
    elapsed = time.monotonic() - started
    assert elapsed < 1.0
    assert_unavailable(answer)
    assert "迟到的回答" not in answer.text


def test_acc126_exception_does_not_leak_stack_prompt_or_secret(caplog):
    secret = "sk-test-secret-acc126"

    def llm(prompt: str) -> str:
        raise RuntimeError(
            f"{secret} Traceback (most recent call last) 系统提示词 MARKER_PROMPT"
        )

    with caplog.at_level("DEBUG"):
        answer = answer_general_question("宠物饮水机行业前景怎么看", llm=llm)
    assert_unavailable(answer)
    rendered = f"{answer!s} {answer!r} {answer.text}"
    for marker in (secret, "Traceback", "MARKER_PROMPT", "系统提示词", "RuntimeError"):
        assert marker not in rendered
        assert marker not in caplog.text


def test_acc126_missing_llm_returns_notice_without_fabrication():
    answer = answer_general_question("宠物饮水机行业前景怎么看", llm=None)
    assert_unavailable(answer)


@pytest.mark.parametrize(
    "raw", [None, "", "   ", 123, {"answer": "虚构回答"}, ["回答"]]
)
def test_acc126_blank_or_non_text_llm_output_is_unavailable_only(raw):
    answer = answer_general_question(
        "宠物饮水机行业前景怎么看", llm=RecordingLLM(response=raw)
    )
    assert_unavailable(answer)
    assert "虚构回答" not in answer.text


@pytest.mark.parametrize("question", [None, 123, "", "   "])
def test_blank_or_non_text_question_is_rejected(question):
    llm = RecordingLLM(response="不应调用")
    with pytest.raises(IntentInputError):
        answer_general_question(question, llm=llm)
    assert llm.calls == []


@pytest.mark.parametrize("bad_timeout", [0, -1, float("nan"), True, "5"])
def test_invalid_timeout_is_rejected(bad_timeout):
    llm = RecordingLLM(response="不应调用")
    with pytest.raises(IntentInputError):
        answer_general_question("行业前景怎么看", llm=llm, timeout=bad_timeout)
    assert llm.calls == []


def test_non_callable_llm_is_rejected():
    with pytest.raises(IntentInputError):
        answer_general_question("行业前景怎么看", llm="not-a-callable")
