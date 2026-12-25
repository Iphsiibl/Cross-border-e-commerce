"""T-210 / FR-017、ACC-010 同一关键词在 CLI 与 Web 两端一致。

覆盖：
- CLI 发起一次完整调研：九个阶段可见、输出 Markdown 报告、无报错；
- Web 发起同一关键词：显示九个阶段状态、呈现同一份报告内容、无报错；
- 两端的阶段状态与最终报告逐字一致。
"""

from __future__ import annotations

import pytest

from interface_support import (
    KEYWORD,
    STAGE_KEYS,
    STAGE_LABELS,
    WebHarness,
    final_frame,
    run_cli,
    stage_frames,
)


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


def test_acc010_cli_runs_full_research_with_nine_visible_stages_and_markdown():
    result = run_cli(f"{KEYWORD}\n/exit\n")

    assert result.exit_code == 0
    assert result.stderr == ""
    lines = result.stage_lines()
    assert [label for label, _ in lines] == list(STAGE_LABELS)
    assert [status for _, status in lines] == ["完成"] * 9

    report = result.report_text()
    assert report.startswith("# 选品调研报告")
    for heading in (
        "## 执行摘要",
        "## 市场概览",
        "## 趋势分析",
        "## 竞品分析",
        "## 利润测算",
        "## 关键词策略",
        "## 评论洞察",
        "## 供应商信息",
        "## 综合评分与建议",
        "## 下一步行动建议",
    ):
        assert heading in report, f"报告缺少章节：{heading}"


def test_acc010_web_shows_nine_stage_statuses_and_same_report(web):
    status, frames = web.post_research({"keyword": KEYWORD})

    assert status == 200
    observed = stage_frames(frames)
    assert [label for label, _ in observed] == list(STAGE_LABELS)
    assert [state for _, state in observed] == ["完成"] * 9

    done = final_frame(frames)
    assert done.data["kind"] == "research"
    assert done.data["report_format"] == "markdown"
    assert done.data["degraded"] is False
    assert done.data["keyword"] == KEYWORD
    assert done.data["text"].startswith("# 选品调研报告")
    assert [stage["key"] for stage in done.data["stages"]] == list(STAGE_KEYS)
    assert [stage["status"] for stage in done.data["stages"]] == ["完成"] * 9


def test_acc010_same_input_gives_identical_stages_and_report_on_both_ends(web):
    cli = run_cli(f"{KEYWORD}\n")
    status, frames = web.post_research({"keyword": KEYWORD})
    assert status == 200

    done = final_frame(frames)
    cli_stages = [(label, state) for label, state in cli.stage_lines()]
    web_stages = [(stage["label"], stage["status"]) for stage in done.data["stages"]]

    assert web_stages == cli_stages
    assert done.data["text"].strip() == cli.report_text().strip()
    assert done.data["text"] in cli.stdout
