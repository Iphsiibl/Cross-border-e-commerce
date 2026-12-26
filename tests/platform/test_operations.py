"""FR-093 同源运维、实例资源和 Jaeger 受控入口。所有 HTTP 上游均为内存替身。"""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.db import connections
from django.test import Client

from accounts.models import WorkspaceMembership
from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME
from platform_scenarios import admin_client, create_account, login

pytestmark = pytest.mark.django_db
API = "/api/operations"
BASE = "/operations/jaeger"
TRACE = "1" * 32
OTHER = "2" * 32
UI = BASE + "/trace/"
DATA = BASE + "/api/v3/traces/"


@pytest.fixture
def admin(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    client = admin_client()
    assert client.get("/api/demo/identities").status_code == 200
    return client


@pytest.fixture
def sample(admin, monkeypatch):
    from observability import operations
    actor = WorkspaceMembership.objects.get(account__user__username=ADMIN_USERNAME)
    demo = WorkspaceMembership.objects.get(role="demo")
    row = dict(
        trace_id=TRACE, time="2026-11-10T00:00:00+00:00", operation="preview", record_id="",
        workspace_id=demo.workspace_id, member_id=demo.pk, shop_id=demo.shop_id,
        actor_id=actor.account.user_id, exported=True, code="missing_rate", slowest="calculate",
        failed_at="calculate", private="raw-secret",
        steps=[dict(name=name, duration_ms=4.1 if name == "calculate" else 1,
                    failed=name == "calculate", extra="raw-secret")
               for name in ("authorize", "validate", "calculate", "present")],
    )
    source = SimpleNamespace(read_recent=Mock(return_value=[row]), status=Mock(return_value=[]))
    monkeypatch.setattr(operations, "_source", lambda: source)
    return row, source


def denied(response):
    assert response.status_code == 403, response.content
    assert set(response.json()) == {"code", "detail"}


def test_572_protected_page_and_api_no_data_for_unauthorized(admin, settings, tmp_path):
    settings.SPA_INDEX_PATH = tmp_path / "index.html"
    settings.SPA_INDEX_PATH.write_text("local", encoding="utf8")
    assert admin.get("/operations").status_code == 200
    assert create_account(admin, username="finance", password=ADMIN_PASSWORD,
                          workspace_code="DEMO", shop_code="US-01", role="finance").status_code == 201
    finance = Client()
    assert login(finance, "finance", ADMIN_PASSWORD).status_code == 200
    assert admin.post("/api/demo/identity", {"username": "demo-operator"},
                      content_type="application/json").status_code == 200
    for client in (Client(), finance, admin):
        for url in (API, "/operations", "/operations/", UI + TRACE, DATA + TRACE, BASE + "/static/ui.js"):
            denied(client.get(url, {"role": "admin"}))


def test_573_577_only_visible_projection_and_current_member_access(admin, sample):
    row, source = sample
    source.read_recent.return_value = [
        dict(row, trace_id=OTHER, actor_id=9999),
        dict(row, trace_id="3"*32, member_id=9999),
        dict(row, trace_id="4"*32, workspace_id=9999),
        dict(row, trace_id="5"*32, shop_id=9999),
        row,
    ]
    response = admin.get(API)
    assert response.status_code == 200 and response["Cache-Control"] == "no-store"
    payload = response.json()
    assert set(payload["metrics"]) == {"cpu", "memory", "disk", "database"}
    assert all(payload["metrics"].values())
    trace, = payload["traces"]
    assert trace["trace_id"] == TRACE and trace["failed_at"] == trace["slowest"] == "calculate"
    assert len(trace["steps"]) == 4 and trace["steps"][2]["failed"]
    assert payload["logs"] == [{"trace_id": TRACE, "time": row["time"], "code": "missing_rate"}]
    for secret in ("actor_id", "workspace_id", "shop_id", "member_id", "raw-secret"):
        assert secret not in str(payload)
    denied(admin.get(API, {"trace_id": OTHER}))
    WorkspaceMembership.objects.get(pk=row["member_id"]).shops.clear()
    denied(admin.get(API, {"trace_id": TRACE}))


def test_573_579_filter_before_limit_and_explicit_shop_revocation(admin, sample):
    row, source = sample
    member = WorkspaceMembership.objects.get(account__user__username=ADMIN_USERNAME)
    member.shops.add(member.shop)
    source.read_recent.return_value = [
        dict(row, member_id=999, actor_id=777, trace_id=f"{i:032x}") for i in range(1, 58)
    ]
    source.read_recent.return_value.insert(0, dict(row, trace_id=OTHER, workspace_id=999))
    assert len(admin.get(API).json()["traces"]) == 50
    assert admin.get(API, {"trace_id": f"{57:032x}"}).json()["traces"][0]["trace_id"] == f"{57:032x}"
    for query in ("?trace_id=a", "?trace_id=", "?trace_id="+"A"*32,
                  f"?trace_id={TRACE}&trace_id={TRACE}", "?token=untrusted"):
        assert admin.get(API + query).status_code == 400
    member.shops.clear()
    assert admin.get(API).json()["traces"] == []


@pytest.mark.django_db(transaction=True)
def test_579_independent_windows_and_simultaneous_trace_filters(admin, sample):
    row, source = sample
    source.read_recent.return_value = [row, dict(row, trace_id=OTHER)]
    second = Client()
    assert login(second, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    both = Barrier(2)
    def fetch(client, trace_id):
        try:
            both.wait(timeout=10)
            data = client.get(API, {"trace_id": trace_id}).json()
            assert [r["trace_id"] for r in data["traces"]] == [trace_id]
            assert [r["trace_id"] for r in data["logs"]] == [trace_id]
        finally:
            connections.close_all()
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(fetch, [admin, second], [TRACE, OTHER]))


def test_575_576_degraded_disk_incomplete_steps_and_unreadable_log(admin, sample, monkeypatch):
    from observability import operations
    row, source = sample
    source.status.return_value = ["追踪已关闭"]
    row["exported"] = False
    data = admin.get(API).json()
    assert data["degraded"] and "追踪已关闭" in data["alerts"] and data["logs"]
    assert admin.get(UI + TRACE).status_code == 503
    source.status.return_value = []
    row["steps"] = []
    data = admin.get(API).json()
    assert data["degraded"] and data["alerts"]
    source.read_recent.side_effect = OSError("raw-secret")
    monkeypatch.setattr(operations.shutil, "disk_usage", Mock(side_effect=OSError("raw-secret")))
    data = admin.get(API).json()
    assert data["degraded"] and data["alerts"] and not data["logs"]
    assert "raw-secret" not in str(data)


@pytest.fixture
def upstream(monkeypatch):
    from observability import jaeger
    client = Mock()
    response = client.getresponse.return_value
    response.status = 200
    response.getheader.return_value = "text/html; charset=utf-8"
    response.read.return_value = b"<html>Jaeger</html>"
    transport = Mock(return_value=client)
    monkeypatch.setattr(jaeger, "HTTPConnection", transport)
    return transport, client, response


def test_574_578_only_fixed_get_assets_and_authorized_single_trace(admin, sample, upstream):
    transport, client, response = upstream
    for url in (BASE, BASE+"/", BASE+"/api/search", BASE+"/api/traces", BASE+"/api/services",
                BASE+"/static/../api/traces", BASE+"/api/traces/"+TRACE+"?url=http://private",
                UI + OTHER, DATA + OTHER):
        assert admin.get(url).status_code in (400, 403, 404)
    assert admin.post(DATA + TRACE).status_code == 405
    assert not transport.called
    page = admin.get(UI + TRACE, HTTP_AUTHORIZATION="private")
    assert page.status_code == 200 and page.content == response.read.return_value
    assert not page.has_header("Location") and page["Cache-Control"] == "no-store"
    assert transport.call_args.args == ("jaeger", 16686)
    assert client.request.call_args.args == ("GET", UI + TRACE)
    assert "private" not in str(client.request.call_args) and "Cookie" not in str(client.request.call_args)
    response.getheader.return_value = "application/javascript"
    assert admin.get(BASE+"/static/js/main.1234.js").status_code == 200
    response.status = 302
    redirect = admin.get(UI + TRACE)
    assert redirect.status_code == 503 and not redirect.has_header("Location")
    client.getresponse.side_effect = TimeoutError("raw-secret")
    unavailable = admin.get(UI + TRACE)
    assert unavailable.status_code == 503 and b"raw-secret" not in unavailable.content


def test_574_577_redact_jaeger_trace_and_verify_identity(admin, sample, upstream):
    _, _, response = upstream
    response.getheader.return_value = "application/json"
    span = {"traceId": TRACE, "spanId": "a"*16, "name": "preview",
            "startTimeUnixNano": "10", "endTimeUnixNano": "15", "status": {"message": "raw-secret"},
            "events": ["raw-secret"], "attributes": [
                {"key": "password", "value": {"stringValue": "raw-secret"}},
                {"key": "code", "value": {"stringValue": "missing_rate"}}]}
    def encode(spans):
        resource = {"attributes": [{"key": "service.name", "value": {"stringValue": "platform"}},
                                   {"key": "token", "value": {"stringValue": "raw-secret"}}]}
        group = {"resource": resource, "scopeSpans": [{"scope": {"name": "raw-secret"}, "spans": spans}]}
        return json.dumps({"result": {"resourceSpans": [group]}, "errors": ["raw-secret"]}).encode()
    response.read.return_value = encode([span])
    body = admin.get(DATA + TRACE)
    assert body.status_code == 200 and b"raw-secret" not in body.content
    assert body.json()["result"]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["name"] == "preview"
    other = dict(span, traceId=OTHER)
    for changed in ([other], [span, other]):
        response.read.return_value = encode(changed)
        assert admin.get(DATA + TRACE).status_code == 503
    response.read.return_value = json.dumps({"services": ["platform", "raw-secret"]}).encode()
    assert admin.get(BASE + "/api/v3/services").json() == {"services": ["platform"]}
    assert admin.get(BASE + "/api/v3/services?service=unknown").status_code == 400
