"""FR-080 本机 HTTP 检索入口与并发许可（§15.1.5、Q-012）。

- 仅监听回环地址，单进程可并发处理请求，关闭日志输出。
- 同时最多 2 个检索请求执行；第三个请求排队超过 5 秒返回 HTTP 429
  与 ``Retry-After``，超时请求不执行查询。
- 处理器允许多个请求同时进入排队逻辑，异常与超时均释放许可。
"""

from __future__ import annotations

import ipaddress
import json
import math
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

from .errors import (
    AuthenticationError,
    SearchInputError,
    SearchUnavailableError,
)

__all__ = [
    "ConcurrencyGate",
    "KnowledgeSearchHttpServer",
    "ManualClock",
    "MonotonicClock",
    "QueueTimeout",
    "SEARCH_PATH",
]

SEARCH_PATH = "/data-lab/knowledge/search"
_MAX_BODY_BYTES = 1_048_576


class MonotonicClock:
    """真实单调时钟，供并发排队计算截止时间。"""

    def now(self) -> float:
        return time.monotonic()


class ManualClock:
    """可控测试时钟：``advance`` 立即推进并唤醒等待队列。"""

    def __init__(self, start: float = 0.0) -> None:
        if isinstance(start, bool) or not isinstance(start, (int, float)):
            raise SearchInputError("时钟起点必须是数字")
        if not math.isfinite(float(start)):
            raise SearchInputError("时钟起点必须是有限数字")
        self._condition = threading.Condition()
        self._now = float(start)
        self._listeners: list[Callable[[], None]] = []

    def now(self) -> float:
        with self._condition:
            return self._now

    def add_listener(self, listener: Callable[[], None]) -> None:
        with self._condition:
            self._listeners.append(listener)

    def advance(self, seconds: float) -> None:
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            raise SearchInputError("推进秒数必须是数字")
        if not math.isfinite(float(seconds)) or seconds < 0:
            raise SearchInputError("推进秒数必须是非负有限数字")
        with self._condition:
            self._now += float(seconds)
            listeners = tuple(self._listeners)
        # 在释放时钟锁后通知等待者，避免与门闩条件锁反向获取。
        for listener in listeners:
            listener()


class QueueTimeout(Exception):
    """排队超过 5 秒预算时抛出，携带 Retry-After 秒数。"""

    def __init__(self, retry_after: int, message: str) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class ConcurrencyGate:
    """限制同时执行的检索查询数，超时拒绝且不进入执行。"""

    def __init__(
        self,
        *,
        max_concurrent: int = 2,
        queue_timeout: float = 5.0,
        clock: MonotonicClock | ManualClock | None = None,
    ) -> None:
        if (
            isinstance(max_concurrent, bool)
            or not isinstance(max_concurrent, int)
            or max_concurrent <= 0
        ):
            raise SearchInputError("max_concurrent 必须是正整数")
        if (
            isinstance(queue_timeout, bool)
            or not isinstance(queue_timeout, (int, float))
            or not math.isfinite(float(queue_timeout))
            or queue_timeout <= 0
        ):
            raise SearchInputError("queue_timeout 必须是正数")
        self._max_concurrent = max_concurrent
        self._queue_timeout = float(queue_timeout)
        self._retry_after = max(1, math.ceil(self._queue_timeout))
        self._clock = MonotonicClock() if clock is None else clock
        self._condition = threading.Condition()
        self._active = 0
        self._waiting = 0
        add_listener = getattr(self._clock, "add_listener", None)
        if callable(add_listener):
            add_listener(self._wake_waiters)

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    @property
    def queue_timeout(self) -> float:
        return self._queue_timeout

    @property
    def retry_after(self) -> int:
        return self._retry_after

    @property
    def active_count(self) -> int:
        with self._condition:
            return self._active

    @property
    def waiting_count(self) -> int:
        with self._condition:
            return self._waiting

    def _wake_waiters(self) -> None:
        with self._condition:
            self._condition.notify_all()

    def wait_for_waiting(self, timeout: float) -> bool:
        """等待至少一个请求进入排队（用于验证排队路径）。"""
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._waiting == 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(timeout=remaining)
            return True

    @contextmanager
    def slot(self) -> Iterator[None]:
        self._acquire()
        try:
            yield
        finally:
            self._release()

    def _acquire(self) -> None:
        with self._condition:
            if self._active < self._max_concurrent:
                self._active += 1
                return
            deadline = self._clock.now() + self._queue_timeout
            self._waiting += 1
            self._condition.notify_all()
            try:
                while True:
                    remaining = deadline - self._clock.now()
                    if remaining <= 0:
                        raise QueueTimeout(
                            self._retry_after,
                            f"检索请求排队超过 {self._queue_timeout:g} 秒，请稍后重试",
                        )
                    if self._active < self._max_concurrent:
                        break
                    self._condition.wait(timeout=remaining)
                self._active += 1
            finally:
                self._waiting -= 1

    def _release(self) -> None:
        with self._condition:
            self._active -= 1
            self._condition.notify_all()


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    block_on_close = False
    request_queue_size = 16

    def __init__(
        self, address: tuple[str, int], service: Any, gate: ConcurrencyGate
    ) -> None:
        super().__init__(address, _SearchHandler)
        self.service = service
        self.gate = gate


class _SearchHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "KnowledgeSearch/1.0"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """关闭默认访问日志，避免输出请求细节与凭据。"""
        return

    def do_POST(self) -> None:  # noqa: N802
        if self._path() != SEARCH_PATH:
            self._send_json(
                404,
                {"error": {"code": "not_found", "message": "接口不存在"}},
            )
            return
        try:
            body = self._read_json_object()
        except SearchInputError as error:
            self._send_json(
                400,
                {"error": {"code": "invalid_request", "message": str(error)}},
            )
            return

        query = body.get("query")
        limit = body.get("limit")
        # 请求体中的 role 等字段一律忽略，角色只由服务端密钥判定。
        api_key = self.headers.get("X-API-Key")
        try:
            with self.server.gate.slot():  # type: ignore[attr-defined]
                response = self.server.service.search(  # type: ignore[attr-defined]
                    query, limit, api_key=api_key
                )
        except QueueTimeout as error:
            self._send_json(
                429,
                {
                    "error": {
                        "code": "queue_timeout",
                        "message": str(error),
                    },
                    "retry_after": error.retry_after,
                },
                headers={"Retry-After": str(error.retry_after)},
            )
        except AuthenticationError as error:
            self._send_json(
                401,
                {"error": {"code": "unauthorized", "message": str(error)}},
            )
        except SearchInputError as error:
            self._send_json(
                400,
                {"error": {"code": "invalid_request", "message": str(error)}},
            )
        except SearchUnavailableError:
            self._send_json(
                503,
                {
                    "error": {
                        "code": "search_unavailable",
                        "message": "知识检索服务暂不可用，请转人工处理",
                    },
                    "escalate_to_human": True,
                },
            )
        except Exception:  # noqa: BLE001 - 不向客户端泄露内部细节
            self._send_json(
                500,
                {
                    "error": {
                        "code": "internal_error",
                        "message": "检索服务内部错误，请转人工处理",
                    },
                    "escalate_to_human": True,
                },
            )
        else:
            self._send_json(200, response.to_dict())

    def do_GET(self) -> None:  # noqa: N802
        if self._path() != SEARCH_PATH:
            self._send_json(
                404,
                {"error": {"code": "not_found", "message": "接口不存在"}},
            )
            return
        self._send_json(
            405,
            {
                "error": {
                    "code": "method_not_allowed",
                    "message": "仅支持 POST",
                }
            },
            headers={"Allow": "POST"},
        )

    def _path(self) -> str:
        return urlsplit(self.path).path

    def _read_json_object(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length) if raw_length is not None else 0
        except ValueError as error:
            raise SearchInputError("Content-Length 非法") from error
        if length <= 0:
            raise SearchInputError("请求体必须是非空 JSON 对象")
        if length > _MAX_BODY_BYTES:
            raise SearchInputError("请求体过大")
        raw = self.rfile.read(length)
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise SearchInputError("请求体必须是合法 JSON") from error
        if not isinstance(decoded, dict):
            raise SearchInputError("请求体必须是 JSON 对象")
        return decoded

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        try:
            self.wfile.write(encoded)
        except (BrokenPipeError, ConnectionResetError):
            return


class KnowledgeSearchHttpServer:
    """监听回环地址的本机 HTTP 检索服务（FR-080）。"""

    def __init__(
        self,
        service: Any,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        max_concurrent: int = 2,
        queue_timeout: float = 5.0,
        clock: MonotonicClock | ManualClock | None = None,
    ) -> None:
        if not callable(getattr(service, "search", None)):
            raise SearchInputError("service 必须提供 search 方法")
        try:
            address = ipaddress.ip_address(host)
        except ValueError as error:
            raise ValueError("host 必须是回环 IP 地址") from error
        if not address.is_loopback:
            raise ValueError("检索服务只允许监听回环地址")
        if (
            isinstance(port, bool)
            or not isinstance(port, int)
            or port < 0
            or port > 65535
        ):
            raise SearchInputError("port 必须在 0～65535 之间")
        self._gate = ConcurrencyGate(
            max_concurrent=max_concurrent,
            queue_timeout=queue_timeout,
            clock=clock,
        )
        self._httpd = _ThreadingHTTPServer((host, port), service, self._gate)
        self._host = host
        self._bound_host = str(self._httpd.server_address[0])
        self._port = int(self._httpd.server_address[1])
        self._thread: threading.Thread | None = None
        self._closed = False

    @property
    def host(self) -> str:
        return self._host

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
        return f"http://{host}:{self._port}{SEARCH_PATH}"

    @property
    def gate(self) -> ConcurrencyGate:
        return self._gate

    @property
    def queue_timeout(self) -> float:
        return self._gate.queue_timeout

    @property
    def max_concurrent(self) -> int:
        return self._gate.max_concurrent

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> "KnowledgeSearchHttpServer":
        if self._closed:
            raise RuntimeError("服务已关闭，不能重新启动")
        if self._thread is not None:
            raise RuntimeError("服务已启动")
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
            name="knowledge-search-http",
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

    def __enter__(self) -> "KnowledgeSearchHttpServer":
        return self.start()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self.stop()
        return False
