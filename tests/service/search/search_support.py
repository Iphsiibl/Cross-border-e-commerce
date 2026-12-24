"""T-504 测试夹具：规则元数据、知识切片、HTTP 请求与并发阻塞替身。"""

from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

from service.search import (
    KnowledgeIndex,
    KnowledgeSearchService,
    KnowledgeSlice,
    Rule,
    SearchUnavailableError,
)

AS_OF = date(2026, 9, 20)
REGION = "US"
CATEGORY = "服装"
STUDENT_KEY = "student-key-001"
TEACHER_KEY = "teacher-key-001"
DEFAULT_API_KEYS = {STUDENT_KEY: "student", TEACHER_KEY: "teacher"}
SEARCH_PATH = "/data-lab/knowledge/search"


def make_rule(rule_id: str, **overrides: Any) -> Rule:
    values: dict[str, Any] = {
        "status": "published",
        "effective_from": date(2026, 1, 1),
        "effective_to": date(2026, 12, 31),
        "region": REGION,
        "category": CATEGORY,
        "platform": "A",
        "version": "v1",
        "source": "S-001",
        "text": "",
    }
    values.update(overrides)
    return Rule(rule_id=rule_id, **values)


def make_slice(
    rule_id: str,
    *,
    text: str = "",
    role: str = "student",
    title: str | None = None,
    section: str = "4.2",
    sha256: str | None = None,
    **rule_overrides: Any,
) -> KnowledgeSlice:
    if sha256 is None:
        sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    rule = make_rule(rule_id, text=text, **rule_overrides)
    return KnowledgeSlice(
        rule=rule,
        title=title if title is not None else rule_id,
        section=section,
        role=role,
        sha256=sha256,
    )


REFUND_TEXT = (
    "买家可在收货后申请退款，退款后剩余可退金额为净实收减去已退金额。"
)
TEACHER_TEXT = "教师答案：退款后剩余可退金额的计算示例与课堂说明。"
FIELD_TEXT = "订单字段 paid_cents 表示订单已支付金额，单位为分。"
DRAFT_TEXT = "退款后处理草稿规则，尚未发布。"
WITHDRAWN_TEXT = "退款后处理已撤回规则。"


def default_slices() -> list[KnowledgeSlice]:
    """发布/草稿/撤回/缺状态/缺版本/缺来源/区域不符/占位有效期与师生切片。"""
    return [
        make_slice(
            "KN-REFUND",
            text=REFUND_TEXT,
            role="student",
            title="退款与净实收",
            section="4.2",
            source="S-001",
            version="v1",
        ),
        make_slice(
            "KN-FIELD",
            text=FIELD_TEXT,
            role="student",
            title="订单字段",
            section="3.1",
            source="S-002",
            version="v1",
        ),
        make_slice(
            "KN-TEACHER",
            text=TEACHER_TEXT,
            role="teacher",
            title="教师解析",
            section="7.1",
            source="S-009",
            version="v1",
        ),
        make_slice(
            "KN-DRAFT",
            text=DRAFT_TEXT,
            role="student",
            status="draft",
        ),
        make_slice(
            "KN-WITHDRAWN",
            text=WITHDRAWN_TEXT,
            role="student",
            status="withdrawn",
        ),
        make_slice(
            "KN-NO-STATUS",
            text="退款后缺少发布状态规则。",
            role="student",
            status=None,
        ),
        make_slice(
            "KN-NO-VERSION",
            text="退款后缺少版本规则。",
            role="student",
            version=None,
        ),
        make_slice(
            "KN-NO-SOURCE",
            text="退款后缺少来源规则。",
            role="student",
            source=None,
        ),
        make_slice(
            "KN-EU",
            text="退款后欧盟地区规则。",
            role="student",
            region="EU",
        ),
        make_slice(
            "KN-NEEDS-REVIEW",
            text="退款后占位有效期规则。",
            role="student",
            effective_to=date(9999, 12, 31),
        ),
    ]


def make_index(slices: list[KnowledgeSlice] | None = None) -> KnowledgeIndex:
    return KnowledgeIndex(default_slices() if slices is None else slices)


def make_service(
    slices: list[KnowledgeSlice] | None = None,
    *,
    api_keys: dict[str, str] | None = None,
    **kwargs: Any,
) -> KnowledgeSearchService:
    values: dict[str, Any] = {
        "as_of": AS_OF,
        "region": REGION,
        "category": CATEGORY,
        "platform": "A",
    }
    values.update(kwargs)
    return KnowledgeSearchService(
        make_index(slices),
        DEFAULT_API_KEYS if api_keys is None else api_keys,
        **values,
    )


@dataclass
class HttpResult:
    status: int
    headers: dict[str, str]
    body: Any
    raw: str


def http_call(
    method: str,
    url: str,
    *,
    payload: Any = None,
    raw_body: bytes | str | None = None,
    api_key: str | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> HttpResult:
    data: bytes | None
    if raw_body is not None:
        data = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    elif payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    else:
        data = None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if api_key is not None:
        request.add_header("X-API-Key", api_key)
    for name, value in (headers or {}).items():
        request.add_header(name, value)

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            status = response.status
            response_headers = {
                key.lower(): value for key, value in response.headers.items()
            }
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8")
        status = error.code
        response_headers = {
            key.lower(): value for key, value in error.headers.items()
        }
    try:
        body: Any = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        body = raw
    return HttpResult(status, response_headers, body, raw)


def post_search(
    server_url: str,
    payload: Any,
    *,
    api_key: str | None = None,
    timeout: float = 10.0,
) -> HttpResult:
    return http_call(
        "POST",
        server_url,
        payload=payload,
        api_key=api_key,
        timeout=timeout,
    )


def start_background_request(
    *,
    url: str,
    payload: Any,
    api_key: str,
    timeout: float = 10.0,
) -> tuple[threading.Thread, dict[str, Any]]:
    """在后台线程发起本机 HTTP 请求，结果与异常写进返回的字典。"""
    holder: dict[str, Any] = {}

    def run() -> None:
        try:
            holder["result"] = post_search(
                url, payload, api_key=api_key, timeout=timeout
            )
        except BaseException as error:  # pragma: no cover - 失败时由断言报告
            holder["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, holder


class BlockingSearchService:
    """在真实服务外记录调用并在指定前 N 个调用处阻塞的替身。

    ``executed`` 只在查询真正进入服务时记录；HTTP 层限流拒绝的请求不会
    出现在 ``calls`` 中，用于验证超时请求未执行查询。
    """

    def __init__(
        self,
        inner: KnowledgeSearchService,
        *,
        block_first: int = 0,
        failing_queries: tuple[str, ...] = (),
    ) -> None:
        self.inner = inner
        self._remaining_blocks = block_first
        self._block_target = block_first
        self._failing_queries = set(failing_queries)
        self._lock = threading.Lock()
        self.release = threading.Event()
        self.all_blocked_entered = threading.Event()
        self.calls: list[str] = []
        self.active = 0
        self.max_active = 0

    def search(self, query: str, limit: int | None = None, *, api_key: str):
        with self._lock:
            self.calls.append(query)
            if query in self._failing_queries:
                raise SearchUnavailableError("知识检索服务暂不可用，请转人工处理")
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            should_block = self._remaining_blocks > 0
            if should_block:
                self._remaining_blocks -= 1
            if self._block_target and self.active >= self._block_target:
                self.all_blocked_entered.set()
        try:
            if should_block:
                if not self.release.wait(timeout=10.0):
                    raise AssertionError("测试阻塞查询未在预期时间内释放")
            return self.inner.search(query, limit, api_key=api_key)
        finally:
            with self._lock:
                self.active -= 1


class FailingThenBlockingService:
    """首次调用抛不可用，其余调用按 BlockingSearchService 阻塞计数。"""

    def __init__(
        self,
        inner: KnowledgeSearchService,
        *,
        block_at_least: int = 2,
    ) -> None:
        self.inner = inner
        self._block_at_least = block_at_least
        self._failed = False
        self._lock = threading.Lock()
        self.release = threading.Event()
        self.all_blocked_entered = threading.Event()
        self.calls: list[str] = []
        self.active = 0
        self.max_active = 0

    def search(self, query: str, limit: int | None = None, *, api_key: str):
        with self._lock:
            self.calls.append(query)
            if not self._failed:
                self._failed = True
                raise SearchUnavailableError("知识检索服务不可用")
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            if self.active >= self._block_at_least:
                self.all_blocked_entered.set()
        try:
            if not self.release.wait(timeout=10.0):
                raise AssertionError("测试阻塞查询未在预期时间内释放")
            return self.inner.search(query, limit, api_key=api_key)
        finally:
            with self._lock:
                self.active -= 1


def run_parallel(calls: list[Callable[[], HttpResult]]) -> list[HttpResult]:
    results: list[HttpResult | None] = [None] * len(calls)
    errors: list[BaseException] = []

    def wrap(index: int, call: Callable[[], HttpResult]) -> None:
        try:
            results[index] = call()
        except BaseException as error:  # pragma: no cover - 失败时由断言报告
            errors.append(error)

    threads = [
        threading.Thread(target=wrap, args=(index, call), daemon=True)
        for index, call in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10.0)
        assert not thread.is_alive(), "并发 HTTP 请求未在超时内结束"
    assert not errors, f"并发请求抛出异常：{errors}"
    return [result for result in results if result is not None]
