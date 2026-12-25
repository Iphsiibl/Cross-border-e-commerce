"""T-210 / FR-017、ACC-128 Web 步骤条呈现阶段失败与跳过。

覆盖：
- 发起 ACC-021 的样本（类目穿透工具失败）：步骤条显示类目穿透失败，其余八个阶段完成；
- 发起 ACC-103 的样本（趋势下行提前终止）：趋势分析之后的七个阶段显示跳过。
"""

from __future__ import annotations

import pytest

from interface_support import KEYWORD, STAGE_LABELS, WebHarness, final_frame, stage_frames


@pytest.fixture()
def web():
    """启动真实本机 Web 服务，测试结束自动关闭。"""
    from research.interface.web import ResearchWebServer

    server = ResearchWebServer()
    server.start()
    harness = WebHarness(server)
    harness.open_session()
    try:
        yield harness
    finally:
        server.stop()


def _final_statuses(frames) -> dict[str, str]:
    done = final_frame(frames)
    return {stage["label"]: stage["status"] for stage in done.data["stages"]}


def test_acc128_category_failure_shows_failed_stage_and_others_completed(web):
    status, frames = web.post_research(
        {"keyword": KEYWORD, "scenario": "category_failure"}
    )

    assert status == 200
    observed = stage_frames(frames)
    assert [label for label, _ in observed] == list(STAGE_LABELS)

    final = _final_statuses(frames)
    assert final["类目穿透"] == "失败"
    for label in STAGE_LABELS:
        if label != "类目穿透":
            assert final[label] == "完成", f"阶段 {label} 应为完成"

    done = final_frame(frames)
    assert done.data["degraded"] is False
    assert "类目穿透：失败" in done.data["text"]


def test_acc128_trend_down_shows_seven_skipped_stages_after_trend(web):
    status, frames = web.post_research({"keyword": KEYWORD, "scenario": "trend_down"})

    assert status == 200
    final = _final_statuses(frames)
    assert final["市场概览"] == "完成"
    assert final["趋势分析"] == "完成"

    skipped = (
        "类目穿透",
        "竞品分析",
        "评论分析",
        "关键词研究",
        "利润测算",
        "供应商寻源",
        "综合评分",
    )
    for label in skipped:
        assert final[label] == "跳过", f"阶段 {label} 应为跳过"

    done = final_frame(frames)
    assert done.data["termination"]["kind"] == "trend_down"
    assert "建议放弃" in done.data["text"]
