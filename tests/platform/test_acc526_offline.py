"""ACC-526：无外网、无令牌完成全过程，日志与连接记录中没有外部请求。

对应规格：specs/platform/FR-087.yaml ACC-526。
"""

from __future__ import annotations

import logging
import re
import socket
from pathlib import Path

import pytest

from platform_helpers import login_payload, setup_payload

REPO_DIR = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_DIR / "apps" / "platform" / "web"
LOOPBACK = {"127.0.0.1", "::1", "localhost", "0.0.0.0"}
EXTERNAL_URL = re.compile(r"https?://(?!(?:127\.0\.0\.1|localhost|\[::1\]))", re.IGNORECASE)


def _web_files() -> list[Path]:
    files = [WEB_DIR / "index.html", WEB_DIR / "vite.config.js"]
    for folder in (WEB_DIR / "src", WEB_DIR / "dist"):
        if folder.is_dir():
            files.extend(p for p in folder.rglob("*") if p.is_file())
    return files


def _strip_js_line_comments(text: str) -> str:
    return "\n".join(line.split("//")[0] for line in text.splitlines())


@pytest.mark.django_db
def test_setup_and_login_make_no_outbound_connection(client, monkeypatch):
    """整个首次创建与登录过程不建立任何非回环连接。"""
    destinations: list[object] = []
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def record_connect(self, address):
        destinations.append(address)
        return real_connect(self, address)

    def record_connect_ex(self, address):
        destinations.append(address)
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", record_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", record_connect_ex)

    assert (
        client.post("/api/setup", data=setup_payload(), content_type="application/json").status_code
        == 201
    )
    assert (
        client.post(
            "/api/auth/login", data=login_payload(), content_type="application/json"
        ).status_code
        == 200
    )
    assert client.get("/api/session").status_code == 200

    for address in destinations:
        if isinstance(address, tuple):
            host = str(address[0])
        else:
            host = str(address)
        assert host in LOOPBACK or host.startswith("/") or host.endswith(".sock"), address


@pytest.mark.django_db
def test_server_logs_contain_no_external_domain(client, caplog):
    with caplog.at_level(logging.DEBUG):
        client.post("/api/setup", data=setup_payload(), content_type="application/json")
        client.post("/api/auth/login", data=login_payload(), content_type="application/json")
        client.get("/api/session")
        client.post("/api/auth/logout")

    logged = "\n".join(
        f"{record.name} {record.getMessage()}" for record in caplog.records
    )
    assert not EXTERNAL_URL.search(logged), logged
    for token in ("api.openai.com", "anthropic.com", "http://", "https://"):
        if token in ("http://", "https://"):
            continue
        assert token not in logged


@pytest.mark.django_db
def test_no_token_or_model_client_is_configured():
    from django.conf import settings

    assert settings.PLATFORM_MODEL_ENABLED is False
    assert settings.PLATFORM_THIRD_PARTY_LOGIN_ENABLED is False
    for name in dir(settings):
        if "TOKEN" in name.upper() or "API_KEY" in name.upper():
            assert not getattr(settings, name)


def test_page_references_no_external_static_resource():
    """前端源码与构建产物都不引用任何外部静态资源地址。"""
    checked = 0
    for path in _web_files():
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if path.suffix.lower() in {".js", ".vue", ".css"}:
            text = _strip_js_line_comments(text)
        assert not EXTERNAL_URL.search(text), path
        assert "src=\"//" not in text, path
        assert "href=\"//" not in text, path
        checked += 1
    assert checked > 0


def test_built_page_is_local_only():
    """构建产物存在时，入口页只引用本地 /static/ 资源。"""
    index = WEB_DIR / "dist" / "index.html"
    if not index.is_file():
        pytest.skip("前端尚未构建，跳过构建产物检查。")
    text = index.read_text(encoding="utf-8")
    assert not EXTERNAL_URL.search(text)
    assert "/static/assets/" in text


@pytest.mark.django_db
def test_third_party_login_extension_point_is_not_enabled(client):
    from accounts import providers

    assert providers.is_enabled() is False
    assert providers.enabled_providers() == {}

    response = client.get("/api/auth/third-party")
    assert response.status_code == 200
    assert response.json() == {"enabled": False, "providers": []}

    # 本版没有任何外部身份提供方入口。
    assert client.get("/api/auth/oauth").status_code == 404
    assert client.get("/api/auth/oauth/callback").status_code == 404


@pytest.mark.django_db
def test_health_endpoint_leaks_no_business_data(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    for value in ("DEMO", "US-01", "USD", "America/Los_Angeles"):
        assert value not in response.content.decode("utf-8")
