"""FR-093 记录真实复算步骤。使用独立临时日志、合成账号和内存采集器。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import re
import sqlite3
from threading import Barrier, Event

import pytest
from django.contrib.auth.models import User
from django.db import DatabaseError, connections

from accounts.models import WorkspaceMembership
from platform_helpers import ADMIN_USERNAME
from records import services
from records.models import Record, RecordEvent
from test_records import manager, post, signed_in, write
from workbench.models import Notification

pytestmark = pytest.mark.django_db(transaction=True)
STEPS = ["authorize", "validate", "calculate", "present", "persist", "audit"]


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_TRACE_DIR", str(tmp_path))
    monkeypatch.setenv("PLATFORM_TRACE_ENABLED", "0")


def _notifications():
    return Notification.objects.filter(kind=Notification.Kind.TRACE_DEGRADED)


def test_575_576_disabled_still_audits_and_sends_one_local_alert(manager, tmp_path):
    writer = signed_in()
    assert write(writer).status_code == 201
    assert write(writer).status_code == 200
    assert RecordEvent.objects.get().success
    notice = _notifications().get()
    assert notice.member.account.user.username == ADMIN_USERNAME
    assert not notice.shop and not notice.read_at and not notice.record_id
    from observability import tracing
    repeated, original = tracing.read_recent()
    assert original["code"] == "ok" and not original["exported"]
    assert [s["name"] for s in repeated["steps"]] == STEPS[:-1]
    assert repeated["trace_id"] != original["trace_id"]
    assert tracing.status() and list(tmp_path.iterdir())


def test_573_real_steps_scope_and_missing_rate(manager, monkeypatch):
    from observability import tracing
    actual = []
    for name in STEPS:
        original = getattr(services, name)

        def observed(*args, call=original, step=name, **kwargs):
            actual.append(step)
            return call(*args, **kwargs)

        monkeypatch.setattr(services, name, observed)
    assert manager.get("/api/demo/identities").status_code == 200
    assert post(manager, "/api/demo/identity", username="demo-operator").status_code == 200
    response = write(manager, rate_source="")
    assert response.status_code == 201
    row, = tracing.read_recent()
    assert [s["name"] for s in row["steps"]] == actual == STEPS
    assert row["code"] == "missing_rate" and row["failed_at"] == "calculate"
    assert [s["name"] for s in row["steps"] if s["failed"]] == ["calculate"]
    assert min(s["duration_ms"] for s in row["steps"]) >= 0
    assert row["slowest"] == max(row["steps"], key=lambda s: s["duration_ms"])["name"]
    assert datetime.fromisoformat(row["time"]).tzinfo
    assert re.fullmatch("[0-9a-f]{32}", row["trace_id"])
    assert row["operation"] == "save" and row["record_id"] == str(response.json()["id"])
    member = WorkspaceMembership.objects.get(role="demo")
    assert row["member_id"] == member.pk
    assert row["actor_id"] == User.objects.get(username=ADMIN_USERNAME).pk
    assert (row["workspace_id"], row["shop_id"]) == (member.workspace_id, member.shop_id)
    assert write(manager, f"/{row['record_id']}/revise").status_code == 201
    revised = tracing.read_recent()[0]
    assert revised["operation"] == "revise" and revised["failed_at"] == ""
    assert revised["record_id"] != row["record_id"]


def test_573_denied_and_unknown_targets_are_not_logged(manager, tmp_path):
    from observability import tracing
    assert write(manager).status_code == 403
    assert write(signed_in("reader")).status_code == 403
    assert write(signed_in(), shop="hidden").status_code == 403
    assert write(signed_in(), "/999/revise").status_code == 403
    assert not tracing.read_recent() and not _notifications().exists()
    assert not list(tmp_path.iterdir())


def test_573_578_rejection_stops_at_failed_step(manager, monkeypatch):
    from observability import tracing
    writer = signed_in()
    assert write(writer, source_id="").status_code == 400
    failure, = tracing.read_recent()
    assert [s["name"] for s in failure["steps"]] == STEPS[:2]
    assert failure["failed_at"] == "validate" and failure["code"] == "failed"

    def fail(*args, **kwargs):
        raise DatabaseError("private-text")

    monkeypatch.setattr(RecordEvent, "save", fail)
    assert write(writer).status_code == 503
    assert not Record.objects.exists() and not RecordEvent.objects.filter(success=True).exists()
    assert not Notification.objects.filter(kind=Notification.Kind.SAVED).exists()
    audit = tracing.read_recent()[0]
    assert audit["code"] == "failed" and audit["failed_at"] == "audit"
    assert not audit["record_id"] and "private-text" not in str(audit)


def test_577_whitelisted_otlp_and_local_log_do_not_change_result(manager, monkeypatch, tmp_path):
    from observability import exporter, tracing
    writer = signed_in()
    marker = "sensitive-complaint"
    monkeypatch.delenv("PLATFORM_TRACE_ENABLED")
    expected = write(writer, "/preview", order_id=marker).json()
    assert not list(tmp_path.iterdir()) and not _notifications().exists()
    sent = []

    class Collector:
        def __init__(self, host, port, timeout):
            assert (host, port) == ("collector", 4318) and 0 < timeout <= 1

        def request(self, method, path, body, headers):
            assert method == "POST" and path == "/v1/traces"
            assert headers["Content-Type"] == "application/json"
            sent.append(json.loads(body))

        def getresponse(self):
            return self

        status = 200

        def read(self, limit):
            return b"{}"

        def close(self):
            pass

    monkeypatch.setattr(exporter, "HTTPConnection", Collector)
    monkeypatch.setenv("PLATFORM_TRACE_ENABLED", "1")
    assert write(writer, "/preview", order_id=marker).json() == expected
    trace, = tracing.read_recent()
    assert trace["exported"] and not _notifications().exists()
    assert trace["operation"] == "preview" and not trace["record_id"]
    assert set(trace) == {"trace_id", "time", "operation", "record_id", "steps", "slowest",
                          "failed_at", "code", "exported", "workspace_id", "shop_id", "actor_id", "member_id"}
    for secret in (marker, "DEMO-FX", "US-01", "finance", "O1-001", "A-01", "rate_source"):
        assert secret not in str(sent) + str(trace)
        assert all(secret.encode() not in p.read_bytes() for p in tmp_path.iterdir())
    assert not any(k in str(sent) for k in ("actor_id", "member_id", "workspace_id", "shop_id", "record_id"))
    root, *children = sent[0]["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert root["name"] == "preview"
    assert [s["name"] for s in children] == STEPS[:4]
    assert all(s["parentSpanId"] == root["spanId"] for s in children)
    for span in [root, *children]:
        assert span["traceId"] == trace["trace_id"] and re.fullmatch("[a-f0-9]{16}", span["spanId"])
        assert int(span["endTimeUnixNano"]) >= int(span["startTimeUnixNano"])


def test_576_transport_and_storage_failures_do_not_break_audit(manager, monkeypatch, tmp_path):
    from observability import exporter, tracing

    def offline(*args, **kwargs):
        raise TimeoutError("private-network")

    monkeypatch.setattr(exporter, "HTTPConnection", offline)
    monkeypatch.setenv("PLATFORM_TRACE_ENABLED", "1")
    writer = signed_in()
    for i in range(2):
        assert write(writer, source_id=f"offline-{i}").status_code == 201
    assert not any(r["exported"] for r in tracing.read_recent())
    assert len(tracing.read_recent()) == 2 and _notifications().count() == 1
    assert tracing.status() and "private-network" not in str(tracing.status())
    (tmp_path / "traces.sqlite3").write_bytes(b"private-storage")
    assert write(writer, source_id="offline-3").status_code == 201
    assert RecordEvent.objects.filter(success=True).count() == 3
    assert not tracing.read_recent() and any("日志" in s for s in tracing.status())
    assert "private-storage" not in str(tracing.status())


def test_579_concurrent_writers_and_disabling_during_save(manager, monkeypatch):
    from observability import tracing
    monkeypatch.setenv("PLATFORM_TRACE_ENABLED", "1")
    start = Barrier(2)
    resume = Event()
    original = services.calculate

    def pause(inputs):
        start.wait(timeout=10)
        assert resume.wait(timeout=10)
        return original(inputs)

    def request(client, suffix):
        try:
            return write(client, suffix).status_code
        finally:
            connections.close_all()

    writer, peer = signed_in(), signed_in("peer")
    with ThreadPoolExecutor(2) as pool:
        with monkeypatch.context() as patch:
            patch.setattr(services, "calculate", pause)
            result = pool.submit(request, writer, "")
            start.wait(timeout=10)
            monkeypatch.setenv("PLATFORM_TRACE_ENABLED", "0")
            resume.set()
            assert result.result(timeout=15) == 201
        assert Record.objects.count() == RecordEvent.objects.filter(success=True).count() == 1
        assert not tracing.read_recent()[0]["exported"]
        start = Barrier(2)
        monkeypatch.setattr(services, "calculate", pause)
        jobs = [pool.submit(request, client, "/preview") for client in (writer, peer)]
        assert [job.result(timeout=15) for job in jobs] == [200, 200]
    recent = tracing.read_recent()
    assert len({r["trace_id"] for r in recent}) == 3
    assert len({r["member_id"] for r in recent[:2]}) == 2
    assert _notifications().count() == 1


def test_576_partial_rejection_recovery_and_next_outage(manager, monkeypatch):
    from observability import exporter, tracing
    responses = iter([b'{"partialSuccess":{"rejectedSpans":"2"}}', b'{}', b'not-json'])
    calls = []

    class Reply:
        status = 200

        def __init__(self, host, port, timeout):
            self.address = host, port

        def connect(self):
            calls.append(self.address)

        def request(self, method, path, *args):
            calls.append((*self.address, method, path))

        def getresponse(self):
            return self

        def read(self, limit):
            return next(responses)

        def close(self):
            pass

    monkeypatch.setattr(exporter, "HTTPConnection", Reply)
    monkeypatch.setenv("PLATFORM_TRACE_ENABLED", "1")
    writer = signed_in()
    for success in [False, True, False]:
        assert write(writer, "/preview").status_code == 200
        assert tracing.read_recent()[0]["exported"] is success
        assert bool(tracing.status()) is not success
    assert calls.count(("collector", 4318)) == 3
    assert calls.count(("jaeger", 16686, "GET", "/operations/jaeger/api/v3/services")) == 3
    assert _notifications().count() == 2


def test_573_577_missing_steps_and_untrusted_fields_degrade_safely(manager, tmp_path):
    from observability import tracing
    assert write(signed_in(), "/preview").status_code == 200
    row, = tracing.read_recent()
    for patch in ({"steps": row["steps"][:-1], "slowest": "authorize"},
                  {"error": "private-text"}, {"steps": []}):
        db = sqlite3.connect(tmp_path / "traces.sqlite3")
        try:
            with db:
                db.execute("UPDATE logs SET entry=?", (json.dumps({**row, **patch}),))
        finally:
            db.close()
        assert tracing.read_recent() == []
        assert any("步骤" in warning for warning in tracing.status())
        assert "private-text" not in str(tracing.status())
