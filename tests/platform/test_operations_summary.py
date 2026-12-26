"""ACC-599 本机回放的预算与运维汇总。只用隔离日志及合成店铺。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import subprocess
import sys
from threading import Barrier
from unittest.mock import Mock

from django.test import Client
from django.utils import timezone
import pytest

from accounts.models import WorkspaceMembership
from observability import operations
from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, PLATFORM_DIR
from platform_scenarios import create_account, login
from syncjobs.models import Job, JobEvent
from test_operations import admin, sample


URL = "/api/operations/summary"


@pytest.fixture(autouse=True)
def local(settings, tmp_path, monkeypatch):
    settings.PLATFORM_MODEL_ENABLED = False
    settings.PLATFORM_MODEL_LIMIT = 0
    monkeypatch.setenv("PLATFORM_TRACE_DIR", str(tmp_path))
    monkeypatch.setenv("PLATFORM_TRACE_ENABLED", "0")


@pytest.mark.django_db
def test_summary_denies_anonymous_demo_finance_and_query_override(admin):
    assert admin.get(URL + "?shop=US-01").status_code == 400
    assert admin.generic("GET", URL, b"{}").status_code == 400
    assert admin.post(URL, {}).status_code == 405
    assert create_account(admin, username="finance", password=ADMIN_PASSWORD, workspace_code="DEMO",
                          shop_code="US-01", role="finance").status_code == 201
    finance = Client()
    assert login(finance, "finance", ADMIN_PASSWORD).status_code == 200
    assert admin.post("/api/demo/identity", {"username": "demo-operator"},
                      content_type="application/json").status_code == 200
    for client in (Client(), finance, admin):
        response = client.get(URL)
        assert response.status_code == 403 and "interfaces" not in response.json()


def job(member, token, seconds):
    now = timezone.now()
    row = Job.objects.create(member=member, shop=member.shop, source="replay", scenario="normal",
                             start=now.date(), end=now.date(), version=0, revision=1, total=5,
                             state="failed", reason="private", trace_id=token*32, token_hash=token*64,
                             available_at=now)
    for action, elapsed in (("submit", -1000), ("claim", 0), ("page", seconds)):
        event = JobEvent.objects.create(job=row, actor="private", action=action, state=row.state, checkpoint=0)
        JobEvent.objects.filter(pk=event.pk).update(time=now+timedelta(seconds=elapsed))


@pytest.mark.django_db
def test_authorized_aggregates_with_elapsed_timeout_and_resource_alert(admin, sample, monkeypatch):
    row, source = sample
    success = dict(row, failed_at="", code="ok",
                   steps=[dict(step, failed=False, duration_ms=15000) for step in row["steps"]])
    source.read_recent.return_value = [dict(row, workspace_id=999), dict(row, member_id=999), success, row]
    member = WorkspaceMembership.objects.get(account__user__username=ADMIN_USERNAME)
    job(member, "a", 60)
    job(member, "b", 2)
    job(WorkspaceMembership.objects.get(role="demo"), "c", 3600)
    monkeypatch.setattr(operations, "_memory", Mock(side_effect=OSError("private-raw")))
    response = admin.get(URL)
    assert response.status_code == 200 and response["Cache-Control"] == "no-store"
    data = response.json()
    assert set(data) == {"interfaces", "tasks", "alerts", "model"}
    assert data["interfaces"] == dict(total=2, failed=1, timeouts=1, average_ms=30003.55, success_rate="50.00%")
    assert data["tasks"] == dict(total=2, failed=2, timeouts=1, average_ms=31000.0)
    assert data["model"] == dict(enabled=False, calls=0, limit=0, used=0, denied=0, timeouts=0)
    for keyword in ("内存", "接口", "任务", "超时"):
        assert any(keyword in alert for alert in data["alerts"])
    for forbidden in ("private", "raw-secret", "actor_id", "trace_id", "reason"):
        assert forbidden not in str(data)


@pytest.mark.django_db
def test_visible_first_then_latest_fifty_and_no_authorization(admin, sample):
    row, source = sample
    source.read_recent.return_value = [dict(row, shop_id=999)] * 90 + [row] * 60
    assert admin.get(URL).json()["interfaces"]["total"] == 50
    WorkspaceMembership.objects.get(pk=row["member_id"]).shops.clear()
    data = admin.get(URL).json()
    assert data["interfaces"] == dict(total=0, failed=0, timeouts=0, average_ms=None, success_rate=None)
    assert data["tasks"] == dict(total=0, failed=0, timeouts=0, average_ms=None)


@pytest.mark.django_db
def test_default_zero_and_model_failures_are_redacted(admin, settings, monkeypatch):
    from observability.budget import invoke
    workspace = WorkspaceMembership.objects.get(account__user__username=ADMIN_USERNAME).workspace_id
    call = Mock(side_effect=[TimeoutError("raw-secret"), RuntimeError("private")])
    assert invoke(workspace, call) is None
    settings.PLATFORM_MODEL_ENABLED = True
    for limit in [True, -1, 0, "10"]:
        settings.PLATFORM_MODEL_LIMIT = limit
        assert invoke(workspace, call) is None
    call.assert_not_called()
    settings.PLATFORM_MODEL_LIMIT = 2
    for _ in range(3):
        assert invoke(workspace, call) is None
    assert call.call_count == 2
    assert invoke(workspace + 1, lambda: 7) == 7
    data = admin.get(URL).json()
    assert data["model"] == dict(enabled=True, calls=2, limit=2, used=2, denied=1, timeouts=1)
    for keyword in ("超时", "预算", "失败"):
        assert any(keyword in alert for alert in data["alerts"])
    assert "raw-secret" not in str(data) and "private" not in str(data)
    monkeypatch.delenv("PLATFORM_TRACE_DIR")
    assert invoke(workspace, call) is None and call.call_count == 2
    degraded = admin.get(URL).json()
    assert not degraded["model"]["enabled"]
    assert any("预算" in alert for alert in degraded["alerts"])


def test_concurrent_threads_do_not_overspend_or_refund_timeouts(settings):
    from observability.budget import invoke
    settings.PLATFORM_MODEL_ENABLED = True
    settings.PLATFORM_MODEL_LIMIT = 2
    gate = Barrier(8)
    callback = Mock(return_value="ok")

    def run(_):
        gate.wait(timeout=15)
        return invoke(1, callback)

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(run, range(8))).count("ok") == 2
    assert invoke(1, callback) is None
    assert callback.call_count == 2


def test_competing_independent_processes_use_the_same_reservations():
    command = """
from django.conf import settings
settings.configure(PLATFORM_MODEL_ENABLED=True, PLATFORM_MODEL_LIMIT=1)
from observability.budget import invoke
print('ready', flush=True)
input()
print(invoke(1, lambda: 'ok'))
"""
    children = [subprocess.Popen([sys.executable, "-c", command], cwd=PLATFORM_DIR, text=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE) for _ in range(3)]
    try:
        assert all(p.stdout.readline().strip() == "ready" for p in children)
        for p in children:
            p.stdin.write("go\n")
            p.stdin.flush()
        results = [p.communicate(timeout=15)[0].strip() for p in children]
        assert sorted(results) == ["None", "None", "ok"]
        assert all(p.returncode == 0 for p in children)
    finally:
        for p in children:
            if p.poll() is None:
                p.kill()
            p.wait()


@pytest.mark.django_db
def test_task_window_skips_pauses_and_counts_expired_pages_once(admin):
    member = WorkspaceMembership.objects.get(account__user__username=ADMIN_USERNAME)
    job(member, "b", 1)
    row = Job.objects.get()
    now = timezone.now()
    JobEvent.objects.filter(job=row).delete()
    for action, elapsed in (
        ("claim", -1000), ("pause", -999), ("resume", -800), ("claim", -799), ("page", -795),
        ("claim", -400), ("page", -395), ("claim", -190), ("claim", -100),
    ):
        event = JobEvent.objects.create(job=row, actor="worker", action=action, state="running", checkpoint=0)
        JobEvent.objects.filter(pk=event.pk).update(time=now+timedelta(seconds=elapsed))
    Job.objects.update(state="running")
    assert admin.get(URL).json()["tasks"] == dict(total=1, failed=0, timeouts=1, average_ms=9000.0)


def test_corrupt_counter_never_falls_back_to_process_local_calls(tmp_path, settings):
    from observability.budget import invoke, summary
    settings.PLATFORM_MODEL_ENABLED = True
    settings.PLATFORM_MODEL_LIMIT = 1
    (tmp_path / "model-budget.sqlite3").write_bytes(b"corrupt")
    callback = Mock()
    assert invoke(5, callback) is None
    callback.assert_not_called()
    alerts = []
    assert not summary(5, alerts)["enabled"] and alerts
