"""T-210 / FR-017 并发与会话隔离。

覆盖：
- 不同会话互不串数据：各自页面只含本会话的对话与报告；
- 同一会话并发发起多次调研时结果各自独立、互不覆盖。
"""

from __future__ import annotations

import threading

import pytest

from interface_support import KEYWORD, WebHarness


@pytest.fixture()
def server():
    """启动真实本机 Web 服务，测试结束自动关闭。"""
    from research.interface.web import ResearchWebServer

    instance = ResearchWebServer()
    instance.start()
    try:
        yield instance
    finally:
        instance.stop()


def test_sessions_do_not_share_conversation_or_report(server):
    first = WebHarness(server)
    first.open_session()
    second = WebHarness(server)
    second.open_session()

    assert first.cookie != second.cookie

    first_status, _ = first.post_research({"keyword": KEYWORD})
    second_status, _ = second.post_research({"keyword": "猫玩具"})
    assert first_status == 200
    assert second_status == 200

    _, page_first, _ = first.get("/")
    _, page_second, _ = second.get("/")

    assert KEYWORD in page_first
    assert "猫玩具" not in page_first
    assert "猫玩具" in page_second
    assert KEYWORD not in page_second


def test_session_with_no_request_shows_no_other_session_data(server):
    first = WebHarness(server)
    first.open_session()
    second = WebHarness(server)
    second.open_session()

    first.post_research({"keyword": KEYWORD})

    _, page_second, _ = second.get("/")
    assert KEYWORD not in page_second


def test_concurrent_requests_in_one_session_stay_independent(server):
    harness = WebHarness(server)
    harness.open_session()

    keywords = ["宠物饮水机", "猫玩具", "狗牵引绳", "智能水杯"]
    results: dict[str, tuple[int, str]] = {}
    barrier = threading.Barrier(len(keywords))

    def worker(keyword: str) -> None:
        barrier.wait()
        status, frames = harness.post_research({"keyword": keyword})
        texts = [
            frame.data.get("text", "")
            for frame in frames
            if frame.event == "done"
        ]
        results[keyword] = (status, texts[0] if texts else "")

    threads = [threading.Thread(target=worker, args=(keyword,)) for keyword in keywords]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)

    assert len(results) == len(keywords)
    for keyword, (status, text) in results.items():
        assert status == 200
        assert keyword in text, f"并发请求 {keyword} 的报告不匹配"
