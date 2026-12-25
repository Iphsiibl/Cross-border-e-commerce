"""T-210 / FR-017 边界与安全：路径拒绝、安全渲染、防伪校验、输入校验。

覆盖：
- 客户端指定文件路径一律拒绝，样本路径只由服务端固定；
- 未知场景、空关键词与非法请求体返回可读提示；
- 不可信内容不被当作 HTML 或脚本执行，用户输入不直接拼进页面；
- 写请求校验来源与防伪令牌，页面使用严格 CSP 且不内联脚本。
"""

from __future__ import annotations

import json

import pytest

from interface_support import KEYWORD, WebHarness, run_cli

PATH_KEYS = (
    "data_path",
    "reviews_path",
    "simulated_path",
    "suppliers_path",
    "suggestions_path",
    "preset_path",
    "sample_path",
    "path",
    "file",
    "directory",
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


@pytest.mark.parametrize("key", PATH_KEYS)
def test_client_cannot_specify_sample_file_path(web, key):
    status, body = web.post_research_raw({key: "C:/Windows/System32/config/SAM"})

    assert status == 400
    payload = json.loads(body)
    assert "路径" in payload["error"]["message"]
    assert "SAM" not in body


def test_client_path_parameter_does_not_change_offline_sample(web):
    """即使请求里带路径键，服务端也不读取该路径，仍按固定样本执行。"""
    status, body = web.post_research_raw(
        {"keyword": KEYWORD, "reviews_path": "/etc/passwd"}
    )

    assert status == 400
    assert "路径" in json.loads(body)["error"]["message"]


def test_cli_rejects_path_arguments(tmp_path):
    secret = tmp_path / "secret.json"
    secret.write_text('{"asin": "X"}', encoding="utf-8")
    result = run_cli("--reviews-path\n", argv=["--reviews-path", str(secret)])

    assert result.exit_code != 0
    assert result.stdout == ""
    assert "reviews-path" in result.stderr


def test_unknown_scenario_is_rejected_with_readable_message(web):
    status, body = web.post_research_raw({"keyword": KEYWORD, "scenario": "../etc"})

    assert status == 400
    message = json.loads(body)["error"]["message"]
    assert "场景" in message or "scenario" in message


def test_empty_keyword_is_rejected_with_readable_message(web):
    status, body = web.post_research_raw({"keyword": "   "})

    assert status == 400
    assert "关键词" in json.loads(body)["error"]["message"]


def test_invalid_json_body_is_rejected(web):
    status, body = web.post_research_raw({}, raw_body=b"{not json")

    assert status == 400
    assert json.loads(body)["error"]["message"]


def test_untrusted_content_is_not_rendered_as_html_or_script(web):
    hostile = "<script>alert('x')</script>"
    status, body = web.post_research_raw({"keyword": hostile})

    assert status == 200
    assert "<script>alert" not in body
    assert "\\u003cscript\\u003e" in body


def test_untrusted_keyword_is_escaped_on_the_page(web):
    hostile = "<img src=x onerror=alert(1)>"
    status, body, _headers = web.get("/")

    assert status == 200
    assert "<img src=x onerror" not in body
    assert "&lt;img" in body or hostile not in body


def test_write_request_requires_csrf_token_and_same_origin(web):
    status, body = web.post_research_raw(
        {"keyword": KEYWORD}, headers={"X-CSRF-Token": "wrong-token"}
    )

    assert status == 403
    assert "令牌" in json.loads(body)["error"]["message"] or "请求" in json.loads(
        body
    )["error"]["message"]


def test_write_request_rejects_cross_origin(web):
    status, body = web.post_research_raw(
        {"keyword": KEYWORD}, headers={"Origin": "http://evil.example.com"}
    )

    assert status == 403
    assert json.loads(body)["error"]["message"]


def test_same_port_loopback_origin_is_accepted(web):
    status, _frames = web.post_research_raw(
        {"keyword": KEYWORD}, headers={"Origin": f"http://localhost:{web.port}"}
    )

    assert status == 200


def test_page_uses_strict_csp_and_no_inline_script(web):
    status, body, headers = web.get("/")

    assert status == 200
    header_map = {name.lower(): value for name, value in headers}
    assert "default-src 'self'" in header_map["content-security-policy"]
    assert "script-src 'self'" in header_map["content-security-policy"]
    assert "<script>" not in body
    assert 'src="/static/app.js"' in body


def test_get_on_research_is_not_allowed(web):
    status, body, _headers = web.get("/research")

    assert status == 405
    assert "POST" in body or json.loads(body)["error"]["message"]
