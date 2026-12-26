"""只读 Jaeger 单链路入口。目标、请求方法和返回字段由本地程序固定。"""
from __future__ import annotations

import json
import re
from http.client import HTTPConnection, HTTPException

from django.http import HttpResponse

from accounts.http import error_response, json_response
from observability.operations import CODES, OPERATIONS, STEPS, admin_only, denied, traces_for

PREFIX = "/operations/jaeger/"
TRACE = re.compile(r"(trace|api/v3/traces)/([0-9a-f]{32})")
ASSET = re.compile(
    r"static/(?:[\w-]+/)*[\w.-]+\.(?:js|css|woff2?|ttf|png|svg|ico|webp)", re.ASCII
)
MAX_BYTES = 16 * 1024 * 1024


def _fetch(path: str) -> tuple[bytes, str]:
    # 不转发请求头、会话或任意查询，不跟踪重定向。
    client = HTTPConnection("jaeger", 16686, timeout=3)
    try:
        client.request("GET", PREFIX + path)
        response = client.getresponse()
        if response.status != 200:
            raise ValueError
        content = response.read(MAX_BYTES + 1)
        if not content or len(content) > MAX_BYTES:
            raise ValueError
        return content, response.getheader("Content-Type", "").split(";")[0].strip().lower()
    finally:
        client.close()


def _span(raw: dict, trace_id: str) -> dict:
    if (raw["traceId"] != trace_id or raw["name"] not in (*OPERATIONS, *STEPS)
            or not re.fullmatch("[0-9a-f]{16}", raw["spanId"])):
        raise ValueError
    span = {"traceId": trace_id, "spanId": raw["spanId"], "name": raw["name"], "status": {}}
    if parent := raw.get("parentSpanId"):
        if not re.fullmatch("[0-9a-f]{16}", parent):
            raise ValueError
        span["parentSpanId"] = parent
    for key in ("startTimeUnixNano", "endTimeUnixNano"):
        if not re.fullmatch("[0-9]{1,20}", raw[key]):
            raise ValueError
        span[key] = raw[key]
    code = raw.get("status", {}).get("code")
    if code in (0, 1, 2, "STATUS_CODE_UNSET", "STATUS_CODE_OK", "STATUS_CODE_ERROR"):
        span["status"]["code"] = code
    for attr in raw.get("attributes", []):
        if attr["key"] == "code" and attr["value"].get("stringValue") in CODES:
            span["attributes"] = [{"key": "code", "value": {"stringValue": attr["value"]["stringValue"]}}]
    return span


def _trace_result(raw: bytes, trace_id: str) -> dict:
    # v3 可分行流式返回。任何一条不属于所请求链路时，都不返回部分内容。
    spans = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        for group in json.loads(line)["result"]["resourceSpans"]:
            for scope in group["scopeSpans"]:
                spans.extend(_span(span, trace_id) for span in scope["spans"])
    if not spans:
        raise ValueError
    resource = {"attributes": [{"key": "service.name", "value": {"stringValue": "platform"}}]}
    return {"result": {"resourceSpans": [
        {"resource": resource, "scopeSpans": [{"scope": {}, "spans": spans}]}
    ]}}


def _asset_urls(body: bytes) -> bytes:
    # 浏览器可能在 Jaeger 设置动态 base 之前就预取模块，避免误请求 trace/static。
    root = PREFIX.encode("ascii") + b"static/"
    for attribute in (b'href="', b'src="'):
        body = body.replace(attribute + b"./static/", attribute + root)
    return body


def _unavailable():
    return error_response("jaeger_unavailable", "链路暂不可用，请返回运维首页查看本地脱敏日志。", 503)


@admin_only
def proxy(request, resource=""):
    if request.GET:
        return error_response("invalid_query", "此入口不接受查询参数。", 400)
    target = TRACE.fullmatch(resource)
    if target:
        kind, trace_id = target.groups()
        traces, _ = traces_for(request, trace_id, [])
        if not traces:
            return denied()
        if not traces[0]["exported"]:
            return _unavailable()
    elif resource != "api/v3/services" and not ASSET.fullmatch(resource):
        return denied()

    try:
        body, content_type = _fetch(resource)
        if resource == "api/v3/services":
            services = json.loads(body)["services"]
            if not isinstance(services, list):
                raise ValueError
            return json_response({"services": ["platform"] if "platform" in services else []})
        if target and kind == "api/v3/traces":
            return json_response(_trace_result(body, trace_id))
        if target:
            if content_type != "text/html":
                raise ValueError
            body = _asset_urls(body)
        elif content_type not in {
            "application/javascript", "text/javascript", "text/css", "font/woff2", "font/woff",
            "font/ttf", "image/png", "image/svg+xml", "image/x-icon", "image/vnd.microsoft.icon",
            "image/webp", "application/octet-stream",
        }:
            raise ValueError
    except (OSError, HTTPException, KeyError, ValueError, TypeError, AttributeError, RecursionError):
        return _unavailable()

    response = HttpResponse(body, content_type=content_type)
    response["Referrer-Policy"] = "no-referrer"
    response["Content-Security-Policy"] = (
        "default-src 'self'; connect-src 'self'; img-src 'self' data:; "
        "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
    )
    return response
