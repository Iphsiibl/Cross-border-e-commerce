"""仅向 Compose 内固定采集器发送 OTLP/HTTP JSON，不继承代理、不跟随重定向。"""
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection
import json
import secrets


@dataclass
class Step:
    name: str
    start: int
    end: int = 0
    failed: bool = False


def _span(trace_id: str, step: Step) -> dict:
    return {
        "traceId": trace_id, "spanId": secrets.token_hex(8), "name": step.name, "kind": 1,
        "startTimeUnixNano": str(step.start), "endTimeUnixNano": str(step.end),
        "status": {"code": 2 if step.failed else 1},
    }


def send(trace_id: str, operation: str, steps: list[Step], code: str) -> bool:
    root = _span(trace_id, Step(operation, steps[0].start, steps[-1].end, code != "ok"))
    root["attributes"] = [{"key": "code", "value": {"stringValue": code}}]
    children = [{**_span(trace_id, s), "parentSpanId": root["spanId"]} for s in steps]
    payload = {"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "platform"}}]},
        "scopeSpans": [{"scope": {"name": "records"}, "spans": [root, *children]}],
    }]}
    with closing(HTTPConnection("collector", 4318, timeout=0.4)) as client:
        client.request("POST", "/v1/traces", json.dumps(payload).encode(), {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            return False
        result = json.loads(response.read(4096))
        partial = result.get("partialSuccess", {})
        return int(partial.get("rejectedSpans", 0)) == 0 and not partial.get("errorMessage")


def warnings() -> list[str]:
    problems = []
    try:
        with closing(HTTPConnection("collector", 4318, timeout=0.4)) as client:
            client.connect()
    except Exception:
        problems.append("追踪采集服务不可用，请检查本机采集器。")
    try:
        with closing(HTTPConnection("jaeger", 16686, timeout=0.4)) as client:
            client.request("GET", "/operations/jaeger/api/v3/services")
            if client.getresponse().status != 200:
                problems.append("Jaeger 尚未就绪。")
    except Exception:
        problems.append("Jaeger 尚未就绪。")
    return problems
