"""T-606 仅使用合成数据和测试专属的仓库外临时目录。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import tempfile
from threading import Barrier

import pytest
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.db import DatabaseError, connection, connections, transaction
from django.test import Client

from accounts import demo
from accounts.models import AccountProfile, DEMO_USERNAME, ErpGrant, WarehouseGrant, WorkspaceMembership
from audit.models import AuthorizationEvent
from backup import archive
from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, REPO_DIR
from platform_scenarios import admin_client, login
from records.models import Record, RecordEvent
from test_records import O1, PASSWORD, post, write
from workbench.models import Notification
from workspaces.models import Shop, Warehouse


pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def directory(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.SECRET_KEY = "archive-only-test-authentication-key"
    with tempfile.TemporaryDirectory(prefix="platform-archive-test-") as tmp:
        settings.PLATFORM_BACKUP_DIR = tmp
        yield Path(tmp)


@pytest.fixture
def writer(directory):
    manager = admin_client()
    assert post(manager, "/api/accounts", username="finance", password=PASSWORD, role="finance",
                workspace_code="DEMO", shop_codes=["US-01"]).status_code == 201
    member = WorkspaceMembership.objects.get(role="finance")
    warehouse = Warehouse.objects.create(workspace=member.workspace, code="WH-01")
    for model in (WarehouseGrant, ErpGrant):
        model.objects.create(membership=member, shop=member.shop, warehouse=warehouse)
    client = Client()
    assert login(client, "finance", PASSWORD).status_code == 200
    assert write(client, rate_source="").status_code == 201
    first = Record.objects.get()
    assert write(client, f"/{first.pk}/revise").status_code == 201
    return client


def recover(info):
    with transaction.atomic():
        archive.restore(info["id"], info["digest"])


def test_563_564_565_offline_manifest_and_safe_preview(directory, writer, settings, django_db_blocker):
    report = archive.create("manual")
    assert report["trigger"] == "manual" and report["duration_ms"] >= 0
    assert datetime.fromisoformat(report["time"]).tzinfo
    path, = directory.iterdir()
    assert path.name == report["id"] + ".json"
    raw = path.read_text("utf-8")
    package = json.loads(raw)
    assert all(secret not in raw for secret in [
        PASSWORD, settings.SECRET_KEY, User.objects.get(username="finance").password,
        *Session.objects.values_list("session_key", flat=True),
    ])
    assert "django_session" not in raw and "password" not in raw
    assert "records_record" in package["tables"] and "records_recordevent" in package["tables"]
    assert report["count"] == sum(map(len, package["tables"].values()))
    with django_db_blocker.block():
        info = archive.inspect(report["id"])
        assert info == archive.inspect(report["id"]) and info["valid"]
        assert info["versions"] == archive.versions()
    assert set(info["versions"]) == {"database", "app", "spec"}
    assert info["counts"]["records"] == 2 and info["counts"]["grants"] >= 5
    assert info["counts"]["events"] >= 3 and len(info["digest"]) == 64
    assert info["checks"] and all(entry["ok"] for entry in info["checks"])
    assert writer.get("/api/session").status_code == 200


@pytest.mark.parametrize("path", ["", "relative", str(REPO_DIR), str(REPO_DIR / ".local")])
def test_563_requires_external_absolute_location(directory, settings, path):
    settings.PLATFORM_BACKUP_DIR = path
    with pytest.raises(archive.BackupError, match="目录"):
        archive.create("manual")
    assert not list(directory.iterdir())


def test_563_rejects_traversal_and_symbolic_links(directory, settings, monkeypatch):
    for bad in ("../x", "a" * 31 + "/", ".", "f" * 33, "", None):
        with pytest.raises(archive.BackupError):
            archive.inspect(bad)
    bid = archive.create("manual")["id"]
    artifact = directory / f"{bid}.json"
    # Windows 无创建符号链接权限时同样能验证检测逻辑。
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda p: p == artifact or original(p))
    with pytest.raises(archive.BackupError):
        archive.inspect(bid)
    monkeypatch.setattr(Path, "is_symlink", lambda p: p == directory or original(p))
    with pytest.raises(archive.BackupError):
        archive.create("manual")


def test_566_round_trip_revision_grants_credentials_and_sessions(writer):
    models = [Record, RecordEvent, WarehouseGrant, ErpGrant, Notification, AuthorizationEvent,
              WorkspaceMembership, WorkspaceMembership.shops.through, AccountProfile]
    def state():
        return [list(model.objects.order_by("pk").values()) for model in models]

    before = state()
    first = archive.inspect(archive.create("manual")["id"])
    assert write(writer, order_id="O2", source_id="O2-001", sales="1200.00000000000000001").status_code == 201
    member = WorkspaceMembership.objects.get(role="finance")
    member.shops.clear()
    WarehouseGrant.objects.all().delete()
    user = member.account.user
    user.set_password("changed-after-archive")
    user.save(update_fields=["password"])
    later = User.objects.create_user("after", password="later-synthetic-password")
    second = archive.inspect(archive.create("before_restore")["id"])
    changed = state()
    assert Session.objects.exists()
    recover(first)
    assert not Session.objects.exists() and writer.get("/api/session").status_code == 401
    assert state() == before
    assert Record.objects.get(version=2).result["contribution_profit"] == "300.00"
    assert Record.objects.get(version=2).inputs == O1
    assert Record.objects.get(version=2).previous.version == 1
    assert not User.objects.get(pk=later.pk).is_active
    assert login(Client(), "finance", PASSWORD).status_code == 401
    assert login(Client(), "finance", "changed-after-archive").status_code == 200
    recover(second)
    assert state() == changed and User.objects.get(pk=later.pk).is_active
    assert Record.objects.get(order_id="O2").inputs["sales"] == "1200.00000000000000001"
    assert archive.inspect(first["id"]) == first


@pytest.mark.parametrize("console", [True, False])
def test_566_restore_before_demo_provisioning_and_return_to_copy(directory, monkeypatch, console):
    printed = []
    monkeypatch.setattr(demo, "has_console", lambda: True)
    monkeypatch.setattr(demo, "print_password", printed.append)
    manager = admin_client()
    original = archive.inspect(archive.create("manual")["id"])
    assert manager.get("/api/demo/identities").status_code == 200
    user = User.objects.get(username=DEMO_USERNAME)
    assert len(printed) == 1 and user.check_password(printed[0])
    profile_id = user.platform_profile.pk
    copy = archive.inspect(archive.create("before_restore")["id"])
    recover(original)
    monkeypatch.setattr(demo, "has_console", lambda: console)
    user.refresh_from_db()
    assert not user.is_active and not AccountProfile.objects.filter(user=user).exists()

    start = Barrier(2)

    def visit(client):
        try:
            start.wait(timeout=10)
            response = client.get("/api/demo/identities")
            assert response.status_code == 200
            assert DEMO_USERNAME in {item["username"] for item in response.json()["items"]}
        finally:
            connections.close_all()

    clients = [Client(), Client()]
    for client in clients:
        assert login(client, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(visit, clients))
    user.refresh_from_db()
    assert user.is_active
    if console:
        assert len(printed) == 2 and user.check_password(printed[1])
    else:
        assert len(printed) == 1 and not user.has_usable_password()
    assert WorkspaceMembership.objects.filter(account__user=user).count() == 1

    def check_demo(client):
        assert login(Client(), DEMO_USERNAME, printed[0]).status_code == 401
        result = post(client, "/api/demo/identity", username=DEMO_USERNAME)
        assert result.status_code == 200
        assert set(result.json()["actions"]) == {"read", "calculate", "save"}
        assert result.json()["shop"]["code"] == "US-01"

    check_demo(clients[0])
    recover(copy)
    assert AccountProfile.objects.get(user=user).pk == profile_id
    assert login(manager, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    check_demo(manager)


def test_566_demo_with_disabled_profile_stays_disabled_after_restore(directory):
    manager = admin_client()
    assert manager.get("/api/demo/identities").status_code == 200
    assert post(manager, f"/api/accounts/{DEMO_USERNAME}/disable", revision=1).status_code == 200
    recover(archive.inspect(archive.create("manual")["id"]))
    assert login(manager, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    assert manager.get("/api/demo/identities").status_code == 200
    assert post(manager, "/api/demo/identity", username=DEMO_USERNAME).status_code == 403
    profile = AccountProfile.objects.get(user__username=DEMO_USERNAME)
    assert not profile.is_active and not profile.user.is_active


def test_567_fail_closed_identity_changed_or_confirmation_stale(writer):
    info = archive.inspect(archive.create("manual")["id"])
    with pytest.raises(archive.BackupError):
        recover({**info, "digest": "f" * 64})
    User.objects.filter(username="finance").update(username="unrelated")
    with pytest.raises(archive.BackupError, match="账号"):
        recover(info)
    assert User.objects.filter(username="unrelated").exists() and Session.objects.exists()


@pytest.mark.parametrize("damage", ["data", "version", "truncated", "signature"])
def test_564_567_damage_retains_failure_without_writing(writer, directory, damage):
    info = archive.inspect(archive.create("manual")["id"])
    path = directory / f'{info["id"]}.json'
    raw = path.read_text("utf-8")
    if damage == "truncated":
        raw = raw[:50]
    elif damage == "data":
        raw = raw.replace("300.00", "301.00")
    elif damage == "version":
        raw = raw.replace(info["versions"]["app"], "wrong-version")
    else:
        raw = raw.replace('"signature":"', '"signature":"invalid')
    assert raw != path.read_text("utf-8")
    path.write_bytes(raw.encode())
    with pytest.raises(archive.BackupError):
        archive.inspect(info["id"])
    with pytest.raises(archive.BackupError):
        recover(info)
    assert path.read_bytes() == raw.encode() and writer.get("/api/session").status_code == 200
    assert Record.objects.get(version=2).result["contribution_profit"] == "300.00"


def test_567_568_restore_failure_rolls_back_all_changes(writer, monkeypatch):
    info = archive.inspect(archive.create("manual")["id"])
    assert write(writer, order_id="O2", source_id="O2").status_code == 201

    def fail(*args, **kwargs):
        raise DatabaseError("private-configuration")

    monkeypatch.setattr(RecordEvent, "save_base", fail)
    with pytest.raises(archive.BackupError) as exc:
        recover(info)
    assert "private-configuration" not in str(exc.value)
    assert Record.objects.count() == RecordEvent.objects.count() == 3
    assert writer.get("/api/session").status_code == 200


def test_569_concurrent_business_write_is_one_snapshot(writer):
    start = Barrier(2)

    def save():
        try:
            start.wait(timeout=10)
            return write(writer, order_id="O2", source_id="O2").status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(save)
        start.wait(timeout=10)
        info = archive.inspect(archive.create("manual")["id"])
        assert task.result(timeout=30) == 201
    assert Record.objects.count() == RecordEvent.objects.count() == 3
    recover(info)
    assert Record.objects.count() == RecordEvent.objects.count() == info["counts"]["records"]
    assert Record.objects.count() in {2, 3} and not Record.objects.filter(event__isnull=True).exists()


@pytest.mark.parametrize("trigger", ["before_upgrade", "before_batch"])
def test_571_disk_failure_then_retry(directory, monkeypatch, trigger):
    def fail(*args):
        raise OSError(28, "private-storage-configuration")
    with monkeypatch.context() as patch:
        patch.setattr(archive.os, "fsync", fail)
        with pytest.raises(archive.BackupError) as exc:
            archive.create(trigger)
        assert "private-storage" not in str(exc.value)
        assert not list(directory.glob("*.json"))
    assert archive.inspect(archive.create(trigger)["id"])["valid"]


def test_571_uncovered_new_business_table_stops_upgrade(directory, monkeypatch):
    introspection = connection.introspection
    current = introspection.table_names()
    monkeypatch.setattr(introspection, "table_names", lambda *a, **kw: current + ["records_newdomain"])
    with pytest.raises(archive.BackupError, match="结构"):
        archive.create("before_upgrade")
    assert not list(directory.iterdir())


def test_563_compose_requires_explicit_exact_mount(directory, settings, monkeypatch):
    mount = directory / "mounted"
    mount.mkdir()
    monkeypatch.setenv("PLATFORM_BACKUP_MOUNT", str(mount))
    for path in ("", str(directory)):
        settings.PLATFORM_BACKUP_DIR = path
        with pytest.raises(archive.BackupError, match="目录"):
            archive.create("manual")
    settings.PLATFORM_BACKUP_DIR = str(mount)
    info = archive.create("manual")
    assert (mount / f'{info["id"]}.json').is_file()


def test_564_trust_root_and_runtime_version_checked(directory, settings, monkeypatch):
    real = settings.SECRET_KEY
    bid = archive.create("manual")["id"]
    settings.SECRET_KEY = "dev-only-insecure-key-change-me-in-local-env"
    with pytest.raises(archive.BackupError, match="密钥"):
        archive.create("manual")
    with pytest.raises(archive.BackupError, match="密钥"):
        archive.inspect(bid)
    settings.SECRET_KEY = "another-installation"
    with pytest.raises(archive.BackupError):
        archive.inspect(bid)
    settings.SECRET_KEY = real
    monkeypatch.setattr(archive, "versions", lambda: {"app": "incompatible"})
    with pytest.raises(archive.BackupError, match="版本"):
        archive.inspect(bid)


def test_571_before_first_maintenance_migration(directory, monkeypatch):
    introspection = connection.introspection
    current = [t for t in introspection.table_names() if t != "maintenance_maintenanceevent"]
    monkeypatch.setattr(introspection, "table_names", lambda *a, **kw: current)
    info = archive.create("before_upgrade")
    assert archive.inspect(info["id"])["valid"]
    current.remove("records_record")
    with pytest.raises(archive.BackupError, match="结构"):
        archive.create("before_upgrade")
