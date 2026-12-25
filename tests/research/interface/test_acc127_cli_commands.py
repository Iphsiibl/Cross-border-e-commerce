"""T-210 / FR-017、ACC-127 CLI 五条命令与未知命令行为。

覆盖：
- ``/help``、``/tools``、``/clear``、``/cache``、``/exit`` 各自返回可读响应；
- ``/exit`` 结束会话并停止后续处理；
- 未知命令 ``/foo`` 返回「未知命令」提示且会话继续。
"""

from __future__ import annotations

from interface_support import KEYWORD, run_cli


def test_acc127_five_commands_each_return_readable_response():
    result = run_cli("/help\n/tools\n/clear\n/cache\n/exit\n")

    assert result.exit_code == 0
    assert result.stderr == ""
    output = result.stdout

    assert "可用命令" in output
    for command in ("/help", "/tools", "/clear", "/cache", "/exit"):
        assert command in output, f"帮助响应缺少命令：{command}"

    assert "market_overview" in output
    assert "supplier" in output
    assert "已清空" in output
    assert "缓存" in output


def test_acc127_exit_ends_session_and_stops_processing():
    result = run_cli(f"/exit\n{KEYWORD}\n")

    assert result.exit_code == 0
    assert "会话已结束" in result.stdout
    assert "选品调研报告" not in result.stdout


def test_acc127_unknown_command_reports_and_keeps_session_alive():
    result = run_cli("/foo\n/tools\n/exit\n")

    assert result.exit_code == 0
    assert "未知命令" in result.stdout
    assert "/foo" in result.stdout
    # 会话继续：未知命令之后仍能收到后续命令的专属响应（/tools 的响应文本
    # 与 /foo 的提示文本不同，若 /foo 结束会话则不会出现）。
    assert "可用的单工具查询维度" in result.stdout
    assert result.stdout.index("未知命令") < result.stdout.index("可用的单工具查询维度")


def test_acc127_cache_command_is_recognised_and_readable_without_claiming_cache():
    result = run_cli("/cache\n/exit\n")

    assert result.exit_code == 0
    output = result.stdout
    assert "缓存" in output
    assert "未启用" in output or "尚未" in output or "随" in output
