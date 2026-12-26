"""ACC-526：无外网、无令牌完成全过程，日志与连接记录中没有外部请求。

对应规格：specs/platform/FR-087.yaml ACC-526。
"""

from __future__ import annotations

import logging
import re
import socket
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from platform_helpers import login_payload, setup_payload

REPO_DIR = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_DIR / "apps" / "platform" / "web"
LOOPBACK = {"127.0.0.1", "::1", "localhost", "0.0.0.0"}
RESOURCE_URL = re.compile(
    r"""(?:https?:|(?:^|['"`]|\burl\(|@import\s+|\b(?:src|href)\s*=)\s*)"""
    r"""(?P<address>//[^\s'"`<>()]+)""",
    re.IGNORECASE,
)


def _has_external_url(text: str) -> bool:
    for match in RESOURCE_URL.finditer(text):
        try:
            address = urlsplit(match["address"])
            if address.username is not None or address.hostname not in {"localhost", "127.0.0.1", "::1"}:
                return True
        except ValueError:
            return True
    return False


def _web_files() -> list[Path]:
    files = [WEB_DIR / "index.html", WEB_DIR / "vite.config.js"]
    for folder in (WEB_DIR / "src", WEB_DIR / "dist"):
        if folder.is_dir():
            files.extend(p for p in folder.rglob("*") if p.is_file())
    return files


def _strip_js_line_comments(text: str) -> str:
    # 优先保留带转义的字符串及模板，冒号后的 // 也可能属于未加引号的 URL。
    tokens = re.compile(
        r"""'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`"""
        r"|(?P<comment>/\*.*?\*/|(?<!:)//[^\n]*)",
        re.DOTALL,
    )
    return tokens.sub(lambda m: " " if m.lastgroup == "comment" else m[0], text)


def _css_text(text: str) -> str:
    tokens = re.compile(
        r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|(?P<comment>/\*.*?\*/)""",
        re.DOTALL,
    )
    return tokens.sub(lambda m: " " if m.lastgroup == "comment" else m[0], text)


class _Page(HTMLParser):
    """保留已解码的属性值，按所在标签处理内嵌代码。"""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if not value:
                continue
            if name in {"srcset", "imagesrcset"}:
                self.parts.extend(value.split(","))
            else:
                self.parts.append(_css_text(value) if name == "style" else value)

    def handle_data(self, data):
        if self.cdata_elem == "script":
            data = _strip_js_line_comments(data)
        elif self.cdata_elem == "style":
            data = _css_text(data)
        self.parts.append(data)


# 构建包中的 XML 命名空间、Vue 错误说明及 Element Plus 弃用提示不加载资源。
LIBRARY_METADATA = re.compile(
    r'(?:xmlns:|"xmlns:xlink":|var \w+=|,\w+=)`http://www\.w3\.org/(?:2000/svg|1998/Math/MathML|1999/xlink)`'
    r"|do not use empty fragment here for https://github\.com/vuejs/vue-next/pull/2485"
    r"|\w+=`https://vuejs\.org/error-reference/#runtime-\$\{\w+\}`"
    r"|ref:`https://element-plus\.org/(?:en-US|zh-CN)/component/[\w.#-]+`"
)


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
    assert not _has_external_url(logged), logged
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


@pytest.mark.parametrize("snippet", [
    'const url = "https://cdn.invalid/app.js"; // comment',
    "fetch('http://cdn.invalid/file')",
    "const url = `https://cdn.invalid/${name}`",
    '<img src="//cdn.invalid/icon.png">',
    '.hero { background: url(https://cdn.invalid/photo.png) }',
])
def test_external_resource_survives_comment_removal(snippet):
    cleaned = _strip_js_line_comments(snippet + "\n// https://comment.invalid/")
    assert "cdn.invalid" in cleaned
    assert "comment.invalid" not in cleaned


@pytest.mark.parametrize("snippet,external", [
    ('const a = "https://localhost.invalid/img"', True),
    ("const a = '//cdn.invalid/img'", True),
    ("const a = `//cdn.invalid/img`", True),
    ('const a = "http://127.0.0.1.invalid/img"', True),
    ('const a = "https://localhost:80@cdn.invalid/img"', True),
    ('const a = "http://localhost:8080/img"', False),
    ('const a = "http://127.0.0.1/img"', False),
    ('const a = "http://[::1]:8080/img"', False),
    ('const a = "text // separator"; // https://cdn.invalid/img', False),
    ('/* "//cdn.invalid/img" */ const a = "/img"', False),
])
def test_external_host_boundary(snippet, external):
    assert _has_external_url(_strip_js_line_comments(snippet)) == external


def test_offline_example_uses_compose_image():
    readme = (WEB_DIR.parent / "README.md").read_text(encoding="utf-8")
    example = readme.split("docker network create --internal", 1)[1].split("```", 1)[0]
    assert re.findall(r"\b[\w-]+-app(?=\n| python )", example) == ["m1-t601-app"] * 2


@pytest.mark.parametrize("suffix,snippet,external", [
    ("vue", '<img src=" //cdn.invalid/file">', True),
    ("vue", '<img src=//cdn.invalid/a>', True),
    ("vue", '<style>.hero{background:url(//cdn.invalid/img)}</style>', True),
    ("vue", '<img src="//localhost:8001/logo.svg">', False),
    ("vue", '<img src="http://[::1]:8001/a">', False),
    ("vue", '<img src="https://localhost.invalid/img">', True),
    ("vue", '<script setup>// ignore //cdn.invalid/a\n</script><template>'
            '<img :src="\'//cdn.invalid/b\'"></template>', True),
    ("vue", '<!-- <img src="//cdn.invalid/a"> --><style>/* url(//cdn.invalid/a) */</style>'
            '<script>// fetch("https://cdn.invalid")\n</script>', False),
    ("html", "<LINK HREF = '  //CDN.invalid/x.css'>", True),
    ("html", '<source srcset="/a 1x, //cdn.invalid/b 2x">', True),
    ("html", '<img src="&#47;&#47;cdn.invalid/img">', True),
    ("html", '<img src=//127.0.0.1:8080/a>', False),
    ("html", '<img src="//localhost:80@cdn.invalid/img">', True),
    ("html", '<img src="/assets/logo.svg"><a href="#local">local</a>', False),
    ("css", "@import '  //cdn.invalid/theme.css';", True),
    ("css", "a{background:URL(  //[::1]:8080/a)}", False),
    ("css", '/* url(https://cdn.invalid/img) */ a{background:url(/img)}', False),
    ("css", 'a{content:"/*";background:url(//cdn.invalid/logo)} /* note */', True),
    ("vue", '<img src="//localhost/a"><img src="//cdn.invalid/b">', True),
    ("vue", '<style>/* note */ a{background:url( "//localhost:8001/icon" )}</style>', False),
    ("html", '<img src="//cdn.invalid@localhost:8001/a">', True),
    ("html", '<script src="//cdn.invalid/a.js"></script>', True),
    ("html", '<img src="//localhost.invalid:8001/logo.svg">', True),
    ("html", '<img src="//localhost:8001/logo.svg">', False),
    ("js", 'const src = "  //cdn.invalid/a";', True),
    ("js", 'const note = "text // separator"; // https://cdn.invalid/a', False),
])
def test_page_resource_boundary(tmp_path, monkeypatch, suffix, snippet, external):
    page = tmp_path / f"sample.{suffix}"
    page.write_text(snippet, encoding="utf-8")
    monkeypatch.setattr(__name__ + "._web_files", lambda: [page])
    if external:
        with pytest.raises(AssertionError, match=page.name):
            test_page_references_no_external_static_resource()
    else:
        test_page_references_no_external_static_resource()


def test_page_references_no_external_static_resource():
    """前端源码与构建产物都不引用任何外部静态资源地址。"""
    checked = 0
    for path in _web_files():
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        suffix = path.suffix.lower()
        if suffix in {".vue", ".html", ".svg"}:
            page = _Page()
            page.feed(text)
            page.close()
            assert not any(_has_external_url(part) for part in page.parts), path
            checked += 1
            continue
        if suffix in {".js", ".mjs", ".ts"}:
            text = _strip_js_line_comments(text)
        if path.is_relative_to(WEB_DIR / "dist") and path.suffix == ".js":
            text = LIBRARY_METADATA.sub("", text)
        if suffix == ".css":
            text = _css_text(text).replace("xmlns='http://www.w3.org/2000/svg'", "")
        assert not _has_external_url(text), path
        checked += 1
    assert checked > 0


def test_built_page_is_local_only():
    """构建产物存在时，入口页只引用本地 /static/ 资源。"""
    index = WEB_DIR / "dist" / "index.html"
    if not index.is_file():
        pytest.skip("前端尚未构建，跳过构建产物检查。")
    text = index.read_text(encoding="utf-8")
    assert not _has_external_url(text)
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
