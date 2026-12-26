"""FR-090 演示身份、会话隔离与审计，不连接外部接口。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import DatabaseError, connections
from django.test import Client

from accounts.models import AccountProfile, WorkspaceMembership
from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, setup_payload
from platform_scenarios import (
    BUSINESS_TEMPLATE, admin_client, create_account, create_workspace, login,
)

pytestmark = pytest.mark.django_db
DEMO = "demo-operator"
CHOICES = "/api/demo/identities"
SWITCH = "/api/demo/identity"
SECRET = "Lilac-9931-Demo"


@pytest.fixture(autouse=True)
def quick_hash(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def switch(client, username=DEMO, **options):
    return client.post(SWITCH, {"username": username, **options}, content_type="application/json")


def denied(response):
    assert response.status_code == 403, response.content
    assert set(response.json()) == {"code", "detail"}


def add(client, username="viewer", workspace="DEMO", shop="US-01", role="viewer"):
    return create_account(client, username=username, password=SECRET,
                          workspace_code=workspace, shop_code=shop, role=role)


@pytest.mark.django_db(transaction=True)
def test_548_fixed_unique_identity_and_single_console_password(monkeypatch, caplog):
    from accounts import demo

    printed = []
    monkeypatch.setattr(demo, "has_console", lambda: True)
    monkeypatch.setattr(demo, "print_password", printed.append)
    client = admin_client()
    assert client.get("/api/session").json()["can_switch"]
    for _ in range(2):
        result = client.get(CHOICES)
        assert result.status_code == 200
        assert DEMO in {x["username"] for x in result.json()["items"]}
    assert len(printed) == 1 and printed[0] != ADMIN_PASSWORD
    assert printed[0] not in caplog.text + result.content.decode()
    assert User.objects.filter(username=DEMO).count() == 1
    assert login(Client(), DEMO, ADMIN_PASSWORD).status_code == 401
    operator = Client()
    assert login(operator, DEMO, printed[0]).status_code == 200
    denied(operator.get(CHOICES))
    denied(switch(operator, ADMIN_USERNAME))
    assert operator.get("/api/shops").json()["total"] == 1
    denied(operator.get("/api/shops?workspace=OPS-01"))
    denied(operator.get("/api/warehouses?workspace=OPS-01"))


@pytest.mark.django_db(transaction=True)
def test_548_headless_console_issues_password_once(monkeypatch, caplog, capsys):
    from accounts import demo

    monkeypatch.setattr(demo, "has_console", lambda: False)
    client = admin_client()
    assert client.get(CHOICES).status_code == 200
    user = User.objects.get(username=DEMO)
    assert not user.has_usable_password()
    assert not capsys.readouterr().out
    printed = []
    monkeypatch.setattr(demo, "has_console", lambda: True)
    monkeypatch.setattr(demo, "print_password", printed.append)
    call_command("demo_password")
    call_command("demo_password")
    assert len(printed) == 1
    assert printed[0] not in caplog.text
    user.refresh_from_db()
    assert user.check_password(printed[0])


def test_548_reserved_username_and_non_configurable_role():
    response = Client().post("/api/setup", setup_payload(username=DEMO), content_type="application/json")
    assert response.status_code == 400
    client = admin_client()
    assert add(client, DEMO).status_code == 400
    assert add(client, role="demo").status_code == 400
    assert client.get(CHOICES).status_code == 200
    assert DEMO in {x["username"] for x in client.get("/api/accounts").json()["items"]}
    denied(client.post(f"/api/accounts/{DEMO}/grants",
                       {"revision": 1, "roles": ["admin"]}, content_type="application/json"))
    assert client.post(f"/api/accounts/{DEMO}/disable", {"revision": 1},
                       content_type="application/json").status_code == 200
    denied(switch(client))
    assert DEMO not in {x["username"] for x in client.get(CHOICES).json()["items"]}
    assert not AccountProfile.objects.get(user__username=DEMO).is_active


def test_548_no_admin_privilege_or_business_target():
    admin = admin_client()
    assert create_workspace(admin, **BUSINESS_TEMPLATE).status_code == 201
    assert add(admin, "biz", "OPS-01", "US-02", "admin").status_code == 201
    assert add(admin).status_code == 201
    assert admin.get(CHOICES).status_code == 200
    denied(switch(admin, "biz"))
    denied(switch(admin, workspace_code="OPS-01"))
    denied(admin.get(CHOICES + "?workspace=OPS-01"))
    for name in ("viewer", "biz"):
        client = Client()
        assert login(client, name, SECRET).status_code == 200
        denied(client.get(CHOICES))
        denied(switch(client, ADMIN_USERNAME))
        assert client.get("/api/session").json()["username"] == name
    assert switch(admin).status_code == 200
    denied(admin.get("/api/shops?workspace=OPS-01"))
    denied(admin.get("/api/grant-options"))
    denied(add(admin, "rogue"))
    assert not User.objects.filter(username="rogue").exists()


def test_549_550_operator_source_permissions_and_audit():
    from accounts.models import IdentitySwitchEvent

    client = admin_client()
    assert client.get(CHOICES).status_code == 200
    data = client.session
    data["workbench_shop"] = "US-02"
    data.save()
    switched = switch(client, role="admin", shop_code="US-02", actor="spoof")
    assert switched.status_code == 200
    assert "workbench_shop" not in client.session
    payload = client.get("/api/session").json()
    assert payload == switched.json()
    assert payload["actor"] == ADMIN_USERNAME and payload["username"] == DEMO
    assert payload["source"] == "演示" and payload["workspace"]["kind"] == "demo"
    assert payload["role"] == "demo" and set(payload["actions"]) == {"read", "calculate", "save"}
    assert payload["shop"]["code"] == "US-01"
    denied(switch(client, "missing"))
    assert client.get("/api/session").json()["username"] == DEMO
    assert switch(client, ADMIN_USERNAME).json()["role"] == "admin"
    events = list(IdentitySwitchEvent.objects.values())
    assert [e["success"] for e in events] == [True, False, True]
    assert [e["previous_role"] for e in events] == ["admin", "demo", "demo"]
    for e in events:
        assert e["actor"] == ADMIN_USERNAME and e["time"] and e["reason"]
        assert e["action"] == "switch_identity" and e["version"] == "不适用"
    assert events[0]["object_id"] == DEMO
    assert "missing" not in str(events)


def test_549_audit_failure_rollback(monkeypatch):
    from accounts.models import IdentitySwitchEvent

    client = admin_client()
    assert client.get(CHOICES).status_code == 200

    def fail(*args, **kwargs):
        raise DatabaseError("private-secret")

    monkeypatch.setattr(IdentitySwitchEvent, "save", fail)
    response = switch(client)
    assert response.status_code == 503 and b"private-secret" not in response.content
    assert client.get("/api/session").json()["username"] == ADMIN_USERNAME
    assert not IdentitySwitchEvent.objects.exists()


@pytest.mark.parametrize("invalid", [DEMO, ADMIN_USERNAME])
def test_551_old_session_revalidates_both_identities(invalid):
    client = admin_client()
    assert client.get(CHOICES).status_code == 200
    assert switch(client).status_code == 200
    AccountProfile.objects.filter(user__username=invalid).update(is_active=False)
    denied(client.get("/api/session"))
    denied(client.get("/api/shops"))


@pytest.mark.django_db(transaction=True)
def test_551_two_sessions_switch_independently():
    from accounts.models import IdentitySwitchEvent

    admin = admin_client()
    assert add(admin).status_code == 201
    second = Client()
    assert login(second, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    barrier = Barrier(2)

    def worker(client, name):
        try:
            barrier.wait(timeout=10)
            assert client.get(CHOICES).status_code == 200
            barrier.wait(timeout=10)
            assert switch(client, name).status_code == 200
            return client.get("/api/session").json()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(worker, [admin, second], [DEMO, "viewer"]))
    assert [r["username"] for r in results] == [DEMO, "viewer"]
    assert all(r["actor"] == ADMIN_USERNAME for r in results)
    assert IdentitySwitchEvent.objects.filter(actor=ADMIN_USERNAME, success=True).count() == 2
    assert WorkspaceMembership.objects.filter(account__user__username=DEMO).count() == 1
