"""T-210 / FR-017 选品调研本机 Web 入口。

依据 FR-017、S-001 §15.3、技术方案「本机 HTTP 运行方式」与 §8「限制同源提交，
写请求校验来源及防伪令牌」：

- 仅监听回环地址，单进程可并发处理请求，关闭访问日志与调试重载；
- 首页为服务端渲染的 HTML；``POST /research`` 以同一次响应的流式事件
  （SSE）逐步下发 T-209 的阶段事件，结束时下发最终报告；
- 阶段状态完全来自管线事件，页面不重算是否跳过；
- **客户端不能指定文件路径**：请求体只接受 ``keyword`` 与服务端声明的场景
  标识，出现路径类字段一律拒绝；
- 会话按 Cookie 隔离，不同会话互不可见；写请求校验防伪令牌与来源；
- 不可信内容不进入页面结构：动态值服务端转义，静态资源单独提供并配合严格
  CSP，密钥与内部异常不进入任何输出。
"""

from __future__ import annotations

from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from .samples import InterfaceInputError, validate_scenario
from .service import ResearchOutcome, ResearchService
from .session import SessionState, SessionStore
from .templates import render_not_found, render_page, static_asset

#: 调研接口路径。
RESEARCH_PATH = "/research"
#: 静态资源路径前缀。
STATIC_PREFIX = "/static/"
#: 会话 Cookie 名。
SESSION_COOKIE = "research_session"
#: 防伪令牌请求头。
CSRF_HEADER = "X-CSRF-Token"

#: 请求体允许的字段（其余一律拒绝）。
ALLOWED_FIELDS = frozenset({"keyword", "scenario"})

#: 路径类字段的识别片段（命中即按「不接受文件路径」拒绝）。
_PATH_MARKERS = ("path", "file", "dir", "folder")

_MAX_BODY_BYTES = 65_536


class RequestRejected(Exception):
    """请求被拒绝：携带 HTTP 状态码与可读提示。"""

    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


def _is_path_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _PATH_MARKERS)


def _sse_payload(payload: dict[str, Any]) -> str:
    """序列化 SSE 数据帧；转义尖括号与 &，避免内容被当作标记解析。"""
    raw = json.dumps(payload, ensure_ascii=False)
    raw = raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return raw


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ResearchInterface/1.0"
    sys_version = ""

    # -- 基础工具 -----------------------------------------------------------
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """关闭访问日志，避免输出请求细节与凭据。"""
        return

    @property
    def server_context(self) -> "ResearchWebServer":
        return self.server  # type: ignore[return-value]

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _send_text(
        self,
        status: int,
        text: str,
        content_type: str = "text/plain; charset=utf-8",
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._send_bytes(status, text.encode("utf-8"), content_type, headers=headers)

    def _send_error_json(
        self,
        status: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(
            {"error": {"code": code, "message": message}}, ensure_ascii=False
        )
        self._send_bytes(
            status,
            body.encode("utf-8"),
            "application/json; charset=utf-8",
            headers=headers,
        )

    def _send_csp(self) -> None:
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self'; connect-src 'self'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'",
        )

    # -- 会话 ---------------------------------------------------------------
    def _read_session(self) -> SessionState | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(raw)
        except Exception:  # noqa: BLE001 - 非法 Cookie 按无会话处理
            return None
        morsel = cookie.get(SESSION_COOKIE)
        if morsel is None:
            return None
        return self.server_context.store.get(morsel.value)

    # -- 请求校验 -----------------------------------------------------------
    def _origin_allowed(self, origin: str) -> bool:
        """来源校验：只接受同端口的回环来源。

        服务只监听回环地址，浏览器可能用 ``127.0.0.1``、``localhost`` 或
        ``[::1]`` 访问同一台机器；这些都算同源，跨主机来源一律拒绝。
        """
        parsed = urlsplit(origin)
        if parsed.scheme != "http":
            return False
        host = parsed.hostname or ""
        try:
            port = parsed.port
        except ValueError:
            return False
        if port != self.server.server_address[1]:
            return False
        if host == "localhost":
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def _check_write_request(self, session: SessionState | None) -> SessionState:
        if session is None:
            raise RequestRejected(403, "no_session", "会话已失效，请刷新页面后重试。")
        token = self.headers.get(CSRF_HEADER)
        if not token or token != session.csrf_token:
            raise RequestRejected(
                403, "invalid_csrf", "请求校验失败，请刷新页面后重试。"
            )
        origin = self.headers.get("Origin")
        if origin and not self._origin_allowed(origin):
            raise RequestRejected(
                403, "invalid_origin", "请求来源不被允许，已拒绝处理。"
            )
        return session

    def _read_request_object(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length) if raw_length is not None else 0
        except ValueError:
            raise RequestRejected(400, "invalid_request", "请求长度非法。") from None
        if length <= 0:
            raise RequestRejected(400, "invalid_request", "请求体必须是非空 JSON 对象。")
        if length > _MAX_BODY_BYTES:
            raise RequestRejected(400, "invalid_request", "请求体过大。")
        raw = self.rfile.read(length)
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RequestRejected(
                400, "invalid_request", "请求体必须是合法 JSON。"
            ) from None
        if not isinstance(decoded, dict):
            raise RequestRejected(400, "invalid_request", "请求体必须是 JSON 对象。")
        return decoded

    def _validate_payload(
        self, payload: dict[str, Any]
    ) -> tuple[str, str]:
        for key in payload:
            if not isinstance(key, str):
                raise RequestRejected(
                    400, "invalid_request", "请求字段名必须为文本。"
                )
            if _is_path_key(key):
                raise RequestRejected(
                    400,
                    "path_not_allowed",
                    "不接受客户端指定文件路径：离线样本路径由服务端固定。",
                )
            if key not in ALLOWED_FIELDS:
                raise RequestRejected(
                    400, "invalid_request", f"不支持的请求字段：{key}"
                )
        keyword = payload.get("keyword")
        if not isinstance(keyword, str) or not keyword.strip():
            raise RequestRejected(400, "invalid_request", "关键词无效：须为非空文本。")
        scenario = payload.get("scenario", "default")
        try:
            checked = validate_scenario(scenario)
        except InterfaceInputError as error:
            raise RequestRejected(400, "invalid_request", str(error)) from None
        return keyword.strip(), checked

    # -- 路由 ---------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == "/":
            self._handle_index()
            return
        if path.startswith(STATIC_PREFIX):
            self._handle_static(path[len(STATIC_PREFIX) :])
            return
        if path == RESEARCH_PATH:
            self._send_error_json(
                405,
                "method_not_allowed",
                "调研接口仅支持 POST。",
                headers={"Allow": "POST"},
            )
            return
        self._send_text(404, render_not_found(), "text/html; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path != RESEARCH_PATH:
            self._send_error_json(404, "not_found", "接口不存在。")
            return
        try:
            session = self._check_write_request(self._read_session())
            payload = self._read_request_object()
            keyword, scenario = self._validate_payload(payload)
        except RequestRejected as rejected:
            self._send_error_json(rejected.status, rejected.code, rejected.message)
            return

        self._handle_research(session, keyword, scenario)

    # -- 处理 ---------------------------------------------------------------
    def _handle_index(self) -> None:
        context = self.server_context
        session = self._read_session()
        headers: dict[str, str] = {}
        if session is None:
            session = context.store.create()
            headers["Set-Cookie"] = (
                f"{SESSION_COOKIE}={session.session_id}; Path=/; HttpOnly; SameSite=Strict"
            )
        body = render_page(
            config_values=context.service.config_display(),
            messages=session.messages,
            stages=session.last_outcome.stages if session.last_outcome else (),
            csrf_token=session.csrf_token,
            scenario=session.scenario,
            notice=session.last_outcome.notice if session.last_outcome else "",
            report=(
                session.last_outcome.text
                if session.last_outcome is not None and session.last_outcome.kind == "research"
                else ""
            ),
        )
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self._send_csp()
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(encoded)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _handle_static(self, name: str) -> None:
        asset = static_asset(name)
        if asset is None:
            self._send_error_json(404, "not_found", "静态资源不存在。")
            return
        content, content_type = asset
        self._send_bytes(200, content.encode("utf-8"), content_type)

    def _handle_research(
        self, session: SessionState, keyword: str, scenario: str
    ) -> None:
        context = self.server_context
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def write_frame(event: str, payload: dict[str, Any]) -> None:
            frame = f"event: {event}\ndata: {_sse_payload(payload)}\n\n"
            try:
                self.wfile.write(frame.encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                raise

        def on_pipeline_event(event: Any) -> None:
            write_frame(
                "stage",
                {
                    "event": event.event,
                    "stage_key": event.stage_key.value,
                    "order": event.order,
                    "label": event.label,
                    "status": event.status.value,
                    "note": event.note,
                },
            )
            # 演示间隔放在「运行中」帧之后，使页面能真正看到运行中的状态。
            if context.stage_delay_seconds > 0 and event.event == "stage_started":
                time.sleep(context.stage_delay_seconds)

        try:
            outcome: ResearchOutcome = context.service.run(
                keyword,
                scenario=scenario,
                on_event=on_pipeline_event,
            )
        except InterfaceInputError as error:
            write_frame("error", {"message": str(error)})
            return
        except Exception:  # noqa: BLE001 - 内部异常只给可读文案
            write_frame("error", {"message": "调研执行失败，请稍后重试或转人工处理。"})
            return

        try:
            context.store.record(session.session_id, keyword, outcome, scenario=scenario)
        except Exception:  # noqa: BLE001 - 会话记录失败不影响已生成的报告
            pass
        write_frame("done", outcome.to_dict())


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    block_on_close = False
    request_queue_size = 16


class ResearchWebServer:
    """监听回环地址的本机选品调研 Web 服务（FR-017）。"""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        service: ResearchService | None = None,
        store: SessionStore | None = None,
        stage_delay_seconds: float = 0.0,
    ) -> None:
        try:
            address = ipaddress.ip_address(host)
        except ValueError as error:
            raise ValueError("host 必须是回环 IP 地址") from error
        if not address.is_loopback:
            raise ValueError("Web 服务只允许监听回环地址")
        if (
            isinstance(port, bool)
            or not isinstance(port, int)
            or port < 0
            or port > 65535
        ):
            raise ValueError("port 必须在 0～65535 之间")
        if stage_delay_seconds < 0:
            raise ValueError("stage_delay_seconds 不能为负数")
        self.service = service if service is not None else ResearchService()
        self.store = store if store is not None else SessionStore()
        self._stage_delay = float(stage_delay_seconds)
        self._httpd = _ThreadingHTTPServer((host, port), _Handler)
        self._httpd.service = self.service  # type: ignore[attr-defined]
        self._httpd.store = self.store  # type: ignore[attr-defined]
        self._httpd.stage_delay_seconds = self._stage_delay  # type: ignore[attr-defined]
        self._bound_host = str(self._httpd.server_address[0])
        self._port = int(self._httpd.server_address[1])
        self._httpd.origin = self.origin  # type: ignore[attr-defined]
        self._thread: threading.Thread | None = None
        self._closed = False

    @property
    def bound_host(self) -> str:
        return self._bound_host

    @property
    def port(self) -> int:
        return self._port

    @property
    def url(self) -> str:
        host = self._bound_host
        if ":" in host:
            host = f"[{host}]"
        return f"http://{host}:{self._port}/"

    @property
    def origin(self) -> str:
        host = self._bound_host
        if ":" in host:
            host = f"[{host}]"
        return f"http://{host}:{self._port}"

    @property
    def stage_delay_seconds(self) -> float:
        return self._stage_delay

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> "ResearchWebServer":
        if self._closed:
            raise RuntimeError("服务已关闭，不能重新启动")
        if self._thread is not None:
            raise RuntimeError("服务已启动")
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
            name="research-interface-http",
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._thread is not None:
            self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def __enter__(self) -> "ResearchWebServer":
        return self.start()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self.stop()
        return False


__all__ = [
    "ALLOWED_FIELDS",
    "CSRF_HEADER",
    "RESEARCH_PATH",
    "SESSION_COOKIE",
    "STATIC_PREFIX",
    "ResearchWebServer",
    "RequestRejected",
]
