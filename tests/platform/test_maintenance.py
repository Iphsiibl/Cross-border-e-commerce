"""FR-092 的 HTTP 与事务边界；只用归档替身，实际介质校验由内核测试承接。"""
import sys
from types import ModuleType

import pytest
from django.contrib.sessions.models import Session
from django.db import DatabaseError, connection
from django.test import Client

from accounts.models import WorkspaceMembership
from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME
from platform_scenarios import admin_client, create_account, login
from workbench.models import Notification
from workspaces.models import Shop

pytestmark = pytest.mark.django_db
API = "/api/maintenance"
BACKUP = "1" * 32
COPY = "2" * 32
VERSIONS = {"app": "local", "database": "sqlite", "spec": "FR-092"}
ITEM = {"id": BACKUP, "time": "2026-11-10T00:00:00+00:00", "trigger": "manual",
        "count": 3, "duration_ms": 42}


class FakeArchive:
    class BackupError(Exception):
        pass

    def __init__(self):
        self.calls = []
        self.digest = "a" * 64
        self.corrupt = self.interrupt = self.full = False

    def versions(self):
        return VERSIONS

    def create(self, trigger):
        self.calls.append(trigger)
        if self.full:
            raise OSError("Traceback private-key")
        return dict(ITEM, id=COPY if trigger == "before_restore" else BACKUP, trigger=trigger)

    def inspect(self, backup_id):
        self.calls.append("inspect")
        if self.corrupt:
            raise self.BackupError("备份损坏。")
        return {"id": backup_id, "valid": True, "versions": VERSIONS, "digest": self.digest,
                "counts": {"records": 1, "grants": 1, "events": 1},
                "checks": [{"name": "完整性", "ok": True}]}

    def restore(self, backup_id, digest):
        assert connection.in_atomic_block and backup_id == BACKUP and digest == self.digest
        self.calls.append("restore")
        Shop.objects.update(display_name="恢复后的店铺")
        Session.objects.all().delete()
        if self.interrupt:
            raise self.BackupError("切换未完成。")


@pytest.fixture
def archive(monkeypatch, settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.PLATFORM_BACKUP_DIR = "/synthetic/backups"
    settings.SECRET_KEY = "synthetic-maintenance-key"
    fake = FakeArchive()
    try:
        import backup as package
    except ModuleNotFoundError:
        package = ModuleType("backup")
        monkeypatch.setitem(sys.modules, "backup", package)
    monkeypatch.setattr(package, "archive", fake, raising=False)
    monkeypatch.setitem(sys.modules, "backup.archive", fake)
    return fake


@pytest.fixture
def admin(archive):
    return admin_client()


def send(client, action, **data):
    return client.post(f"{API}/{action}", data, content_type="application/json")


def preview(client):
    r = send(client, "preview", id=BACKUP)
    assert r.status_code == 200, r.content
    assert r.json()["counts"]["records"] == 1 and "digest" not in r.json()
    return r.json()["token"]


def test_562_admin_only_page_api_and_no_writes(admin, archive, settings, tmp_path):
    settings.SPA_INDEX_PATH = tmp_path / "index.html"
    settings.SPA_INDEX_PATH.write_text("platform", encoding="utf-8")
    assert admin.get("/maintenance").status_code == 200
    result = admin.get(API)
    assert result.status_code == 200
    data = result.json()
    assert data["database"] and data["directory"] == settings.PLATFORM_BACKUP_DIR
    assert data["versions"] == VERSIONS and not data["items"] and data["last_success"] is None
    assert settings.SECRET_KEY not in str(data)
    from maintenance.models import MaintenanceEvent
    assert create_account(admin, username="finance", password=ADMIN_PASSWORD,
                          workspace_code="DEMO", shop_code="US-01", role="finance").status_code == 201
    finance = Client()
    assert login(finance, "finance", ADMIN_PASSWORD).status_code == 200
    assert admin.get("/api/demo/identities").status_code == 200
    assert admin.post("/api/demo/identity", {"username": "demo-operator"},
                      content_type="application/json").status_code == 200
    for client in (Client(), finance, admin):
        responses = [client.get("/maintenance"), client.get("/maintenance/"), client.get(API)]
        for name in ("backup", "verify", "preview", "restore"):
            responses.append(send(client, name, id=BACKUP, role="admin", confirm=True))
        for response in responses:
            assert response.status_code == 403, response.content
            assert set(response.json()) == {"code", "detail"}
    assert not archive.calls and not MaintenanceEvent.objects.exists() and not Notification.objects.exists()


def test_563_564_570_manual_backup_inspection_and_corruption(archive, admin):
    assert send(admin, "backup", directory="unsafe").status_code == 400
    assert send(admin, "verify", id="../private-key").status_code == 400
    assert not archive.calls
    created = send(admin, "backup")
    assert created.status_code == 201 and created.json() == ITEM
    summary = admin.get(API).json()
    assert summary["items"] == [ITEM] and summary["last_success"] == ITEM
    event, = summary["events"]
    assert event["actor"] == ADMIN_USERNAME and event["action"] == "backup"
    assert event["success"] and event["backup_id"] == BACKUP and event["time"] and event["reason"]
    check = send(admin, "verify", id=BACKUP).json()
    assert check["checks"][0]["ok"] and check["valid"] and "digest" not in check
    assert check == send(admin, "verify", id=BACKUP).json()
    archive.corrupt = True
    assert send(admin, "verify", id=BACKUP).status_code == 400
    assert admin.get(API).json()["items"] == [ITEM]


def test_565_requires_explicit_confirmation_and_current_session_preview(archive, admin):
    other = Client()
    assert login(other, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    token = preview(admin)
    for client, key, confirmation, proof in (
        (admin, BACKUP, "true", token), (admin, BACKUP, 1, token), (other, BACKUP, True, token),
        (admin, COPY, True, token), (admin, BACKUP, True, "forged"),
    ):
        response = send(client, "restore", id=key, token=proof, confirm=confirmation)
        assert response.status_code == 400 and set(response.json()) == {"code", "detail"}
    archive.digest = "f" * 64
    assert send(admin, "restore", id=BACKUP, token=token, confirm=True).status_code == 400
    assert "before_restore" not in archive.calls and "restore" not in archive.calls
    assert token not in str(admin.get(API).json()) and not Notification.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_566_570_confirm_recheck_snapshot_restore_audit_and_relogin(archive, admin):
    proof = preview(admin)
    response = send(admin, "restore", id=BACKUP, token=proof, confirm=True)
    assert response.status_code == 200 and response.json()["previous_id"] == COPY
    assert archive.calls == ["inspect", "inspect", "before_restore", "restore"]
    assert admin.get(API).status_code == 403
    assert not Session.objects.exists()
    assert login(admin, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    summary = admin.get(API).json()
    assert summary["items"][0]["id"] == COPY
    event, copy = summary["events"]
    assert event["actor"] == ADMIN_USERNAME and event["action"] == "restore" and event["success"]
    assert event["backup_id"] == BACKUP and event["previous_id"] == COPY
    assert copy["action"] == "backup" and copy["success"]
    assert proof not in str(summary) and archive.digest not in str(summary)
    assert send(admin, "restore", id=BACKUP, token=proof, confirm=True).status_code == 400


@pytest.mark.parametrize("fault", ["corrupt", "restore", "audit", "before_restore"])
def test_567_restore_rolls_back_on_damage_interruption_or_audit_failure(archive, admin, monkeypatch, fault):
    from maintenance.models import MaintenanceEvent

    original = Shop.objects.get().display_name
    proof = preview(admin)
    archive.corrupt = fault == "corrupt"
    archive.interrupt = fault == "restore"
    archive.full = fault == "before_restore"
    if fault == "audit":
        real = MaintenanceEvent.save

        def fail(self, *args, **kwargs):
            if self.action == "restore" and self.success:
                raise DatabaseError("private-key")
            return real(self, *args, **kwargs)
        monkeypatch.setattr(MaintenanceEvent, "save", fail)
    response = send(admin, "restore", id=BACKUP, token=proof, confirm=True)
    assert response.status_code == (400 if fault == "corrupt" else 503)
    assert set(response.json()) == {"code", "detail"}
    assert Shop.objects.get().display_name == original
    summary = admin.get(API).json()
    assert "private-key" not in str(summary) + str(response.json())
    event = summary["events"][0]
    assert event["action"] == "restore" and not event["success"] and event["reason"]
    if fault in ("audit", "restore"):
        assert event["previous_id"] == COPY and summary["items"][0]["id"] == COPY
    else:
        assert "restore" not in archive.calls


def test_563_571_missing_directory_failure_and_recovery(archive, admin, settings):
    settings.PLATFORM_BACKUP_DIR = ""
    response = send(admin, "backup")
    assert response.status_code == 400 and "目录" in response.json()["detail"]
    assert not archive.calls and not admin.get(API).json()["items"]
    assert admin.get("/api/workbench").json()["notifications"][0]["target"] == "#backup"
    settings.PLATFORM_BACKUP_DIR = "/synthetic/backups"
    archive.full = True
    assert send(admin, "backup").status_code == 503
    assert Notification.objects.count() == 2
    assert "private-key" not in str(admin.get(API).json())
    archive.full = False
    assert send(admin, "backup").status_code == 201
    assert admin.get(API).json()["last_success"] == ITEM


def test_571_batch_and_upgrade_must_stop_until_backup_succeeds(archive, admin):
    from accounts.services import resolve_scope
    from maintenance import services

    scope = resolve_scope(WorkspaceMembership.objects.get().account.user)
    operations = []
    archive.full = True
    with pytest.raises(services.Failure):
        services.before_batch(scope, lambda: operations.append("batch"))
    with pytest.raises(services.Failure):
        services.before_upgrade()
    assert not operations and Notification.objects.count() == 2
    archive.full = False
    services.before_batch(scope, lambda: operations.append("batch"))
    assert services.before_upgrade()["trigger"] == "before_upgrade"
    assert operations == ["batch"]
    assert archive.calls == ["before_batch", "before_upgrade"] * 2

def test_565_replacing_preview_invalidates_older_confirmation_and_failing_checks(admin, archive, monkeypatch):
    stale = preview(admin)
    current = preview(admin)
    assert current != stale
    assert send(admin, "restore", id=BACKUP, token=stale, confirm=True).status_code == 400
    inspect = archive.inspect
    monkeypatch.setattr(archive, "inspect", lambda key: {
        **inspect(key), "checks": [{"name": "完整性", "ok": False}]
    })
    assert send(admin, "restore", id=BACKUP, token=current, confirm=True).status_code == 400
    assert "before_restore" not in archive.calls and "restore" not in archive.calls


def test_571_revoked_administrator_cannot_start_batch_or_backup(archive, admin):
    from accounts.services import resolve_scope
    from maintenance import services

    member = WorkspaceMembership.objects.get()
    scope = resolve_scope(member.account.user)
    member.role = "finance"
    member.save(update_fields=["role"])
    with pytest.raises(services.Failure) as caught:
        services.before_batch(scope, lambda: pytest.fail("权限撤销后不得执行批处理"))
    assert caught.value.status == 403
    assert send(admin, "backup").status_code == 403
    assert not archive.calls and not Notification.objects.exists()
