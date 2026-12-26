"""ACC-568 / 571，覆盖请求互斥、启动迁移与备份持久化边界。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest
import yaml
from django.core.management.base import CommandError
from django.http import HttpResponse
from django.test import RequestFactory

from platform_helpers import REPO_DIR

RESTORE = "/api/maintenance/restore"


@pytest.mark.parametrize("path", [RESTORE, "/api/records", "/api/demo/identities"])
def test_restore_rejects_overlapping_requests_and_releases(path):
    from backup.gate import RestoreGate

    entered, resume = Event(), Event()
    requests = RequestFactory()
    seen = []

    def hold(request):
        seen.append(request.path)
        entered.set()
        assert resume.wait(5)
        raise RuntimeError("模拟切换失败")

    slow = RestoreGate(hold)
    normal = RestoreGate(lambda request: HttpResponse(status=201))
    req = requests.get(path) if path.endswith("identities") else requests.post(path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(slow, requests.post(RESTORE))
        try:
            assert entered.wait(3)
            second = pool.submit(normal, req).result(timeout=2)
            assert second.status_code == 503 and b"maintenance_busy" in second.content
        finally:
            resume.set()
        with pytest.raises(RuntimeError):
            first.result()
    assert seen == [RESTORE]
    assert normal(req).status_code == 201


def test_overlap_allows_business_requests_but_blocks_switch():
    from backup.gate import RestoreGate, maintenance_lock

    normal = RestoreGate(lambda request: HttpResponse(status=201))
    with maintenance_lock(exclusive=False) as ok:
        assert ok
        assert normal(RequestFactory().post("/api/maintenance/backup")).status_code == 201
        assert normal(RequestFactory().post(RESTORE)).status_code == 503
    assert normal(RequestFactory().post(RESTORE)).status_code == 201


@pytest.mark.parametrize("pending,existing", [(False, True), (True, False), (True, True)])
def test_upgrade_only_after_required_backup(monkeypatch, pending, existing):
    from maintenance.management.commands import safe_migrate as cmd

    order = []
    monkeypatch.setattr(cmd, "_pending", lambda: pending)
    monkeypatch.setattr(cmd, "_installed", lambda: existing)
    monkeypatch.setattr(cmd, "_prepare_upgrade", lambda: order.append("backup"))
    monkeypatch.setattr(cmd, "call_command", lambda *a, **kw: order.append("migrate"))
    cmd.Command().handle(verbosity=0)
    assert order == (["backup"] if pending and existing else []) + ["migrate"]


def test_backup_failure_stops_upgrade_without_exposing_details(monkeypatch):
    from maintenance.management.commands import safe_migrate as cmd

    monkeypatch.setattr(cmd, "_pending", lambda: True)
    monkeypatch.setattr(cmd, "_installed", lambda: True)
    monkeypatch.setattr(cmd, "_prepare_upgrade", Mock(side_effect=OSError("disk-secret")))
    migrate = Mock()
    monkeypatch.setattr(cmd, "call_command", migrate)
    with pytest.raises(CommandError, match="备份") as exc:
        cmd.Command().handle(verbosity=0)
    assert "disk-secret" not in str(exc.value)
    migrate.assert_not_called()


def test_backup_volume_is_independent_and_requires_explicit_opt_in():
    compose = yaml.safe_load((REPO_DIR / "deploy/compose/compose.yaml").read_text("utf8"))
    app = compose["services"]["app"]
    assert "backup-data" in compose["volumes"]
    assert "backup-data:/var/lib/platform-backups" in app["volumes"]
    assert app["environment"]["PLATFORM_BACKUP_DIR"] == "${PLATFORM_BACKUP_DIR:-}"
    assert "safe_migrate" in (REPO_DIR / "apps/platform/entrypoint.py").read_text("utf8")


def test_gate_precedes_session_and_authentication(settings):
    assert settings.MIDDLEWARE[0] == "backup.gate.RestoreGate"


@pytest.mark.django_db(transaction=True)
def test_initial_upgrade_and_its_audit_commit_together(monkeypatch):
    from django.contrib.auth.models import User
    from maintenance import services
    from maintenance.management.commands import safe_migrate as cmd

    monkeypatch.setattr(cmd, "_pending", lambda: True)
    monkeypatch.setattr(cmd, "_installed", lambda: True)
    monkeypatch.setattr(cmd, "_prepare_upgrade", lambda: {"id": "test"})
    monkeypatch.setattr(cmd, "call_command", lambda *a, **kw: User.objects.create(username="migration"))
    monkeypatch.setattr(services, "record_backup", Mock(side_effect=OSError("audit")))
    with pytest.raises((CommandError, OSError)):
        cmd.Command().handle(verbosity=0)
    assert not User.objects.filter(username="migration").exists()
