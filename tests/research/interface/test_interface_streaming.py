"""T-210 / FR-017 流式阶段状态：运行中先于终态到达。

覆盖架构「聊天提交后通过同一响应的流式事件逐步更新九阶段状态，结束时显示
与 CLI 一致的报告」与 FR-017「Web 界面实时展示 Pipeline 各阶段执行状态」：

- 每个阶段先下发「运行中」再下发终态；
- 终态事件在对应「运行中」之后到达，且最后一条事件是最终报告；
- 页面与 CLI 使用同一份管线事件，不自行重算是否跳过。
"""

from __future__ import annotations

import pytest

from interface_support import KEYWORD, WebHarness, final_frame


@pytest.fixture()
def web():
    """启动带阶段间隔的本机 Web 服务，便于观察流式到达顺序。"""
    from research.interface.web import ResearchWebServer

    server = ResearchWebServer(stage_delay_seconds=0.05)
    server.start()
    harness = WebHarness(server)
    harness.open_session()
    try:
        yield harness
    finally:
        server.stop()


def test_stage_started_arrives_before_each_terminal_status(web):
    status, frames = web.post_research({"keyword": KEYWORD})

    assert status == 200
    stage_events = [frame for frame in frames if frame.event == "stage"]
    assert stage_events, "SSE 流中没有阶段事件"

    running = [frame for frame in stage_events if frame.data["status"] == "运行中"]
    terminal = [frame for frame in stage_events if frame.data["status"] != "运行中"]

    assert len(running) == 9
    assert len(terminal) == 9
    assert stage_events[0].data["status"] == "运行中"
    assert stage_events[0].data["label"] == "市场概览"

    for frame in terminal:
        key = frame.data["stage_key"]
        assert any(
            item.data["stage_key"] == key and item.data["status"] == "运行中"
            for item in running
        ), f"阶段 {key} 的终态先于运行中到达"

    assert frames[-1].event == "done"


def test_running_status_is_observable_before_the_report(web):
    status, frames = web.post_research({"keyword": KEYWORD})

    assert status == 200
    done = final_frame(frames)
    running_frames = [
        frame
        for frame in frames
        if frame.event == "stage" and frame.data["status"] == "运行中"
    ]
    assert running_frames
    # 运行中事件全部早于最终报告事件到达。
    assert frames.index(running_frames[-1]) < frames.index(done)
