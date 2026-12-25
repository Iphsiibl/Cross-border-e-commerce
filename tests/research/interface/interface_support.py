"""T-210 / FR-017、FR-018 双端交互的测试辅助（离线、无副作用）。

提供：
- ``run_cli``：在内存流中驱动真实 CLI 入口，返回标准输出、标准错误与退出码；
- ``WebHarness``：启动真实本机 HTTP 服务并用真实 HTTP 客户端访问；
- ``read_sse``：按行读取 SSE 流，保留到达顺序，用于核对流式事件顺序。

所有样本均为仓库内已验收的授权离线样本，测试不联网、不写业务数据。
"""

from __future__ import annotations

import http.client
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any

KEYWORD = "宠物饮水机"
SITE = "US"

#: 九阶段固定顺序与中文标签（FR-003）。
STAGE_LABELS = (
    "市场概览",
    "趋势分析",
    "类目穿透",
    "竞品分析",
    "评论分析",
    "关键词研究",
    "利润测算",
    "供应商寻源",
    "综合评分",
)

STAGE_KEYS = (
    "market_overview",
    "trend",
    "category",
    "competitors",
    "reviews",
    "keywords",
    "profit",
    "suppliers",
    "score",
)

#: CLI 阶段行格式：``[序号/9] 标签：状态``。
STAGE_LINE = re.compile(r"^\[(\d)/9\]\s+(.+?)：(完成|失败|跳过|运行中)$", re.M)


@dataclass
class CliRun:
    """一次真实 CLI 运行的结果。"""

    stdout: str
    stderr: str
    exit_code: int

    def stage_lines(self) -> list[tuple[str, str]]:
        """返回 CLI 打印的 ``(阶段标签, 状态)`` 列表，按出现顺序。"""
        return [(match.group(2), match.group(3)) for match in STAGE_LINE.finditer(self.stdout)]

    def report_text(self) -> str:
        """取 CLI 输出中的 Markdown 报告正文（以报告标题起始）。"""
        marker = "# 选品调研报告"
        start = self.stdout.find(marker)
        assert start >= 0, "CLI 输出中没有调研报告"
        return self.stdout[start:].strip()


def run_cli(
    lines: str, *, argv: list[str] | None = None, service: object | None = None
) -> CliRun:
    """用真实 CLI 入口执行一段输入，返回标准输出、标准错误与退出码。"""
    from research.interface.cli import run_cli as _run_cli

    stdout = io.StringIO()
    stderr = io.StringIO()
    exit_code = _run_cli(
        argv if argv is not None else [],
        stdin=io.StringIO(lines),
        stdout=stdout,
        stderr=stderr,
        service=service,
    )
    return CliRun(stdout=stdout.getvalue(), stderr=stderr.getvalue(), exit_code=exit_code)


@dataclass
class SseFrame:
    """一条 SSE 事件。"""

    event: str
    data: dict[str, Any] = field(default_factory=dict)


def read_sse(response: http.client.HTTPResponse) -> list[SseFrame]:
    """按行读取 SSE 流并返回事件列表（保持到达顺序）。"""
    frames: list[SseFrame] = []
    event: str | None = None
    data_lines: list[str] = []
    while True:
        raw = response.readline()
        if not raw:
            break
        line = raw.decode("utf-8").rstrip("\r\n")
        if line == "":
            if event is not None:
                payload = json.loads("\n".join(data_lines)) if data_lines else {}
                frames.append(SseFrame(event=event, data=payload))
            event = None
            data_lines = []
            continue
        if line.startswith("event:"):
            event = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:") :].lstrip())
    if event is not None:
        payload = json.loads("\n".join(data_lines)) if data_lines else {}
        frames.append(SseFrame(event=event, data=payload))
    return frames


class WebHarness:
    """启动真实本机 HTTP 服务并用真实 HTTP 客户端访问。"""

    def __init__(self, server: Any) -> None:
        self.server = server
        self.host = server.bound_host
        self.port = server.port
        self.cookie: str | None = None
        self.csrf_token: str | None = None

    # -- 会话 ---------------------------------------------------------------
    def open_session(self) -> str:
        """访问首页取得会话 Cookie 与防伪令牌，返回会话标识。"""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=30)
        try:
            connection.request("GET", "/")
            response = connection.getresponse()
            body = response.read().decode("utf-8")
            assert response.status == 200, response.status
            for header in response.getheaders():
                if header[0].lower() == "set-cookie":
                    self.cookie = header[1].split(";")[0]
            match = re.search(
                r'<meta name="csrf-token" content="([^"]*)"', body
            )
            assert match is not None, "首页缺少防伪令牌"
            self.csrf_token = match.group(1)
            assert self.cookie is not None, "首页未下发会话 Cookie"
            return self.cookie
        finally:
            connection.close()

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"Accept": "text/event-stream"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.csrf_token:
            headers["X-CSRF-Token"] = self.csrf_token
        if extra:
            headers.update(extra)
        return headers

    # -- 请求 ---------------------------------------------------------------
    def post_research(
        self,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, list[SseFrame]]:
        """提交一次调研并读完 SSE 流，返回状态码与事件列表。"""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=60)
        try:
            connection.request(
                "POST",
                "/research",
                body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    **self._headers(headers),
                },
            )
            response = connection.getresponse()
            if response.status != 200:
                response.read()
                return response.status, []
            frames = read_sse(response)
            return response.status, frames
        finally:
            connection.close()

    def post_research_raw(
        self,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> tuple[int, str]:
        """提交一次调研并返回原始响应正文（用于核对转义与原始字节）。"""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=60)
        try:
            body = (
                raw_body
                if raw_body is not None
                else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            )
            connection.request(
                "POST",
                "/research",
                body=body,
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    **self._headers(headers),
                },
            )
            response = connection.getresponse()
            return response.status, response.read().decode("utf-8")
        finally:
            connection.close()

    def get(self, path: str) -> tuple[int, str, list[tuple[str, str]]]:
        """发起一次 GET，返回状态码、正文与响应头。"""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=30)
        try:
            connection.request("GET", path, headers=self._headers())
            response = connection.getresponse()
            body = response.read().decode("utf-8")
            return response.status, body, list(response.getheaders())
        finally:
            connection.close()


def stage_frames(frames: list[SseFrame]) -> list[tuple[str, str]]:
    """从 SSE 事件中取出每个阶段的最终状态 ``(标签, 状态)``。

    管线每个阶段先发 ``stage_started``（运行中）再发终态事件；此处按阶段
    归并，只保留最终状态，顺序取阶段首次出现顺序。
    """
    order: list[str] = []
    latest: dict[str, tuple[str, str]] = {}
    for frame in frames:
        if frame.event != "stage":
            continue
        key = frame.data.get("stage_key", "")
        if key not in latest:
            order.append(key)
        latest[key] = (frame.data.get("label", ""), frame.data.get("status", ""))
    return [latest[key] for key in order]


def all_stage_frames(frames: list[SseFrame]) -> list[tuple[str, str]]:
    """按到达顺序返回全部阶段事件 ``(标签, 状态)``，用于核对流式顺序。"""
    return [
        (frame.data.get("label", ""), frame.data.get("status", ""))
        for frame in frames
        if frame.event == "stage"
    ]


def final_frame(frames: list[SseFrame]) -> SseFrame:
    """取出最后一条 ``done`` 事件。"""
    done = [frame for frame in frames if frame.event == "done"]
    assert done, "SSE 流中没有 done 事件"
    return done[-1]


def error_frame(frames: list[SseFrame]) -> SseFrame:
    """取出 ``error`` 事件。"""
    errors = [frame for frame in frames if frame.event == "error"]
    assert errors, "SSE 流中没有 error 事件"
    return errors[-1]
