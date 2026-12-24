"""T-202 意图识别与通用问答并发只读、结果互不污染。"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

from research.intent import Intent, answer_general_question, classify_intent


def test_concurrent_classifications_do_not_share_state():
    items = [(f"宠物饮水机-{i}-profit", "profit", f"keyword-{i}") for i in range(16)]
    barrier = threading.Barrier(len(items))

    def llm(prompt: str) -> str:
        for text, intent, keyword in items:
            if text in prompt:
                return json.dumps(
                    {
                        "intent": intent,
                        "keyword": keyword,
                        "marketplace": "US",
                        "additional_params": {"序号": keyword},
                    },
                    ensure_ascii=False,
                )
        raise AssertionError("未匹配输入")

    def run(item):
        text, intent, keyword = item
        barrier.wait()
        return classify_intent(text, llm=llm)

    with ThreadPoolExecutor(max_workers=len(items)) as pool:
        results = list(pool.map(run, items))

    for (text, intent, keyword), result in zip(items, results):
        assert result.intent is Intent(intent)
        assert result.keyword == keyword
        assert result.additional_params["序号"] == keyword
        assert result.degraded is False


def test_concurrent_general_answers_are_isolated():
    questions = [f"问题编号<{i}>请回答" for i in range(12)]
    barrier = threading.Barrier(len(questions))

    def llm(prompt: str) -> str:
        for q in questions:
            if q in prompt:
                return f"回答-{q}"
        raise AssertionError("未匹配问题")

    def run(q):
        barrier.wait()
        return q, answer_general_question(q, llm=llm)

    with ThreadPoolExecutor(max_workers=len(questions)) as pool:
        pairs = list(pool.map(run, questions))

    for q, answer in pairs:
        assert answer.available is True
        assert answer.text == f"回答-{q}"


def test_timeout_does_not_block_concurrent_requests():
    release = threading.Event()
    slow_text = "慢请求"
    fast_text = "快请求"

    def llm(prompt: str) -> str:
        if slow_text in prompt:
            release.wait(5)
            return json.dumps({"intent": "profit", "keyword": "慢"}, ensure_ascii=False)
        return json.dumps({"intent": "supplier", "keyword": "快"}, ensure_ascii=False)

    barrier = threading.Barrier(2)

    def run_slow():
        barrier.wait()
        return classify_intent(slow_text, llm=llm, timeout=0.05)

    def run_fast():
        barrier.wait()
        return classify_intent(fast_text, llm=llm, timeout=2)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            slow_future = pool.submit(run_slow)
            fast_future = pool.submit(run_fast)
            fast = fast_future.result(timeout=3)
            slow = slow_future.result(timeout=3)
    finally:
        release.set()

    assert fast.intent is Intent.SUPPLIER
    assert fast.keyword == "快"
    assert slow.intent is Intent.QNA
    assert slow.degraded is True
    assert slow.degradation_reason == "llm_timeout"
