"""T-210 / FR-018、ACC-131 密钥与内部异常不泄露到双端输出。

覆盖：
- 设置测试用 API Key 后运行完整调研：标准输出、标准错误、日志记录均不含密钥字符串；
- 界面与报告只显示「已配置」状态；未设置密钥时显示「未配置」；
- 接口不产生日志文件，输出通道中不含密钥。
"""

from __future__ import annotations

import logging

import pytest

from interface_support import KEYWORD, WebHarness, final_frame, run_cli

SECRET = "sk-t210-verify-9f3a2b-secret-value"
SECRET_ENV = "OPENAI_API_KEY"


@pytest.fixture()
def web(monkeypatch):
    """按当前环境变量启动真实本机 Web 服务。"""
    from research.interface.web import ResearchWebServer

    server = ResearchWebServer()
    server.start()
    harness = WebHarness(server)
    harness.open_session()
    try:
        yield harness
    finally:
        server.stop()


def _start_web():
    """在设置环境变量之后启动服务，使配置按当前环境读取。"""
    from research.interface.web import ResearchWebServer

    server = ResearchWebServer()
    server.start()
    harness = WebHarness(server)
    harness.open_session()
    return server, harness


def test_acc131_cli_output_does_not_contain_secret(monkeypatch, caplog):
    monkeypatch.setenv(SECRET_ENV, SECRET)
    with caplog.at_level(logging.DEBUG):
        result = run_cli(f"{KEYWORD}\n/exit\n")

    assert result.exit_code == 0
    assert SECRET not in result.stdout
    assert SECRET not in result.stderr
    assert "已配置" in result.stdout
    assert SECRET not in caplog.text


def test_acc131_web_page_and_stream_do_not_contain_secret(monkeypatch):
    monkeypatch.setenv(SECRET_ENV, SECRET)
    server, harness = _start_web()
    try:
        status, body, _headers = harness.get("/")
        assert status == 200
        assert SECRET not in body
        assert "<dt>LLM API Key</dt><dd>已配置</dd>" in body

        status, frames = harness.post_research({"keyword": KEYWORD})
        assert status == 200
        assert SECRET not in str(frames)
        assert SECRET not in str(final_frame(frames).data.get("text", ""))
    finally:
        server.stop()


def test_acc131_unconfigured_key_is_reported_as_not_configured(monkeypatch):
    monkeypatch.delenv(SECRET_ENV, raising=False)
    server, harness = _start_web()
    try:
        status, body, _headers = harness.get("/")
        assert status == 200
        # 精确定位到 LLM API Key 那一行，不受页面其它「未配置」文本影响。
        assert "<dt>LLM API Key</dt><dd>未配置</dd>" in body
        assert "<dt>LLM API Key</dt><dd>已配置</dd>" not in body
        assert SECRET not in body
    finally:
        server.stop()


def test_acc131_interface_writes_no_log_file_with_secret(monkeypatch, tmp_path):
    monkeypatch.setenv(SECRET_ENV, SECRET)
    monkeypatch.chdir(tmp_path)

    result = run_cli(f"{KEYWORD}\n/exit\n")

    assert result.exit_code == 0
    assert SECRET not in result.stdout
    assert SECRET not in result.stderr
    produced = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert produced == [], f"接口不应写出日志文件：{produced}"
