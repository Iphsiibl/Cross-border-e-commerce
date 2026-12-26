"""FR-089 账号与店仓授权，全部使用本机合成数据。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.contrib.auth.models import User
from django.db import DatabaseError, connections
from django.test import Client

from accounts.models import AccountProfile, WorkspaceMembership
from platform_scenarios import BUSINESS_TEMPLATE, admin_client, create_workspace, login
from workspaces.models import Shop, Warehouse, Workspace

pytestmark = pytest.mark.django_db
PASSWORD = "Synthetic-Pepper-7946"


@pytest.fixture
def admin(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    client = admin_client()
    workspace = Workspace.objects.get(code="DEMO")
    Shop.objects.create(workspace=workspace, code="US-02", display_name="第二店",
                        site="US", currency="USD", timezone="America/Los_Angeles")
    Warehouse.objects.create(workspace=workspace, code="W1", display_name="一号仓")
    return client


def post(client, path, **data):
    return client.post("/api/" + path, data, content_type="application/json")


def create(client, name="reader", **extra):
    data = dict(username=name, password=PASSWORD, workspace_code="DEMO",
                role="viewer", shop_code="US-01")
    data.update(extra)
    return post(client, "accounts", **data)


def session(name="reader"):
    client = Client()
    assert login(client, name, PASSWORD).status_code == 200
    return client


def denied(response):
    assert response.status_code == 403, response.content
    assert set(response.json()) == {"code", "detail"}


def change(client, revision=1, **extra):
    return post(client, "accounts/reader/grants", revision=revision, **extra)


def audit(client):
    response = client.get("/api/accounts/reader/audit")
    assert response.status_code == 200
    return response.json()["items"]


@pytest.mark.django_db(transaction=True)
def test_535_restart_multirole_duplicate_and_initial_scope(admin):
    assert admin.get("/api/session").json()["shop"]["code"] == "US-01"
    denied(admin.get("/api/shops/US-01"))
    result = create(admin, roles=["finance", "admin"], shop_codes=["US-01", "US-02"])
    assert result.status_code == 201
    assert result.json()["enabled"] is True
    assert result.json()["workspace"]["code"] == "DEMO"
    assert set(result.json()["shop_codes"]) == {"US-01", "US-02"}
    assert create(admin, password="Different-9876-Abc").status_code == 409
    connections.close_all()
    reader = session()
    assert set(reader.get("/api/session").json()["roles"]) == {"admin", "finance"}
    assert reader.get("/api/shops").json()["total"] == 2


@pytest.mark.parametrize("roles,manage,save", [
    (["admin"], True, False), (["finance"], False, True),
    (["viewer"], False, False), (["finance", "admin"], True, True),
])
def test_536_537_role_boundaries(admin, roles, manage, save):
    assert create(admin, roles=roles).status_code == 201
    client = session()
    actions = client.get("/api/session?role=admin").json()["actions"]
    assert ("save" in actions) == save
    assert ("manage" in actions) == manage
    assert ("restore" in actions) == manage
    response = create(client, "other")
    if manage:
        assert response.status_code == 201
    else:
        denied(response)
        denied(change(client, roles=["admin"]))
        assert not User.objects.filter(username="other").exists()
    assert client.get("/api/shops/US-01").status_code == 200
    denied(client.get("/api/shops/US-02?role=admin"))


def test_537_539_filter_before_count_and_recheck_session(admin):
    assert create(admin).status_code == 201
    assert create(admin, "other", shop_code="US-02").status_code == 201
    client = session()
    for path in ("shops", "workspaces/DEMO/shops"):
        assert [s["code"] for s in client.get("/api/" + path).json()["items"]] == ["US-01"]
    assert client.get("/api/summary").json()["shops"] == 1
    assert b"other" not in client.get("/api/accounts").content
    denied(client.get("/api/accounts/other"))
    denied(client.get("/api/shops?workspace=foreign&workspace=DEMO"))
    AccountProfile.objects.filter(user__username="reader").update(is_active=False)
    for path in ("session", "summary", "shops", "accounts"):
        denied(client.get("/api/" + path))
    assert login(Client(), "reader", PASSWORD).status_code in (401, 403)


PAIR = {"shop": "US-01", "warehouse": "W1"}


def test_538_540_intersection_and_revocation_on_old_session(admin):
    assert create(admin, shop_codes=["US-01", "US-02"]).status_code == 201
    client = session()
    from accounts.models import ErpGrant
    member = WorkspaceMembership.objects.get(account__user__username="reader")
    shop = member.shop
    warehouse = Warehouse.objects.get(code="W1")
    erp = ErpGrant.objects.create(membership=member, shop=shop, warehouse=warehouse)
    path = "/api/warehouses/US-01/W1"
    denied(client.get(path))
    assert client.get("/api/warehouses").json() == {"items": [], "total": 0}
    assert change(admin, warehouses=[PAIR]).status_code == 200
    assert client.get(path).status_code == 200
    assert client.get("/api/warehouses").json()["total"] == 1
    erp.warehouse = None
    erp.save()
    denied(client.get(path + "?erp_grant=W1"))
    assert client.get("/api/warehouses").json()["total"] == 0
    erp.warehouse = warehouse
    erp.save()
    assert change(admin, 2, warehouses=[]).status_code == 200
    denied(client.get(path))
    assert change(admin, 3, shop_codes=["US-02"]).status_code == 200
    denied(client.get("/api/shops/US-01"))
    assert client.get("/api/shops/US-02").status_code == 200
    assert client.get("/api/session").json()["shop"]["code"] == "US-02"
    assert change(admin, 4, shop_codes=[]).status_code == 200
    for resource in ("shops", "warehouses", "accounts", "summary"):
        denied(client.get("/api/" + resource))
    assert "US-02" not in client.get("/api/session").content.decode()
    assert audit(admin)[-1]["action"] == "revoke"


def test_541_542_disable_and_safe_audit(admin):
    assert create(admin).status_code == 201
    reader = session()
    denied(reader.get("/api/accounts/reader/audit"))
    denied(change(reader, roles=["admin"], reason="private-secret"))
    assert change(admin, roles=["finance"]).status_code == 200
    assert "save" in reader.get("/api/session").json()["actions"]
    assert post(admin, "accounts/reader/disable", revision=2).status_code == 200
    assert login(Client(), "reader", PASSWORD).status_code in (401, 403)
    assert reader.get("/api/shops").status_code in (401, 403)
    assert admin.get("/api/accounts").json()["total"] == 1
    assert len(admin.get("/api/accounts?include_disabled=1").json()["items"]) == 2
    events = audit(admin)
    assert [(e["action"], e["success"]) for e in events] == [
        ("create", True), ("change", False), ("change", True), ("disable", True)]
    for event in events:
        assert event["actor"] and event["time"] and event["reason"]
        assert event["object_id"] == "reader" and event["version"] == "不适用"
    for secret in (PASSWORD, User.objects.get(username="reader").password,
                   "private-secret", "Traceback", "password"):
        assert secret not in str(events)


def test_543_rollback_on_audit_failure(admin, monkeypatch):
    from audit.models import AuthorizationEvent
    def fail(*args, **kwargs):
        raise DatabaseError("private-secret")

    assert create(admin).status_code == 201
    monkeypatch.setattr(AuthorizationEvent, "save", fail)
    response = change(admin, roles=["admin"])
    assert response.status_code == 503 and b"private-secret" not in response.content
    assert create(admin, "new").status_code == 503
    assert not User.objects.filter(username="new").exists()
    assert post(admin, "accounts/reader/disable", revision=1).status_code == 503
    assert session().get("/api/session").json()["roles"] == ["viewer"]
    assert len(audit(admin)) == 1


@pytest.mark.django_db(transaction=True)
def test_543_concurrent_replace_only_once(admin):
    assert create(admin).status_code == 201
    barrier = Barrier(2)

    def worker(role):
        try:
            client = Client()
            client.cookies = admin.cookies.copy()
            barrier.wait(timeout=10)
            response = change(client, roles=[role])
            return response.status_code, role
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(worker, ["admin", "finance"]))
    assert [code for code, _ in results] == [200, 409]
    record = admin.get("/api/accounts/reader").json()
    assert record["revision"] == 2 and record["roles"] == [results[0][1]]
    assert sum(e["success"] for e in audit(admin) if e["action"] == "change") == 1


@pytest.mark.parametrize("invalid", [
    {"roles": ["buyer"]}, {"shop_codes": ["US-01", "missing"]},
    {"warehouses": [dict(PAIR, warehouse="missing")]}, {"roles": [None]},
    {"warehouses": [dict(PAIR, shop="US-02")]},
])
def test_invalid_assignment_is_atomic(admin, invalid):
    assert create(admin, "bad", **invalid).status_code == 400
    assert not User.objects.filter(username="bad").exists()
    assert create(admin).status_code == 201
    assert change(admin, **invalid).status_code == 400
    assert admin.get("/api/accounts/reader").json()["revision"] == 1


@pytest.mark.parametrize("missing", ["code", "shop_code", "source_label"])
def test_business_partial_values_do_not_generate_facts(admin, missing):
    values = dict(BUSINESS_TEMPLATE)
    del values[missing]
    assert create_workspace(admin, **values).status_code == 400
    assert not Workspace.objects.filter(kind="business").exists()


def test_configure_only_in_own_workspace(admin):
    assert admin.get("/api/grant-options").json() == {
        "shops": ["US-01", "US-02"], "warehouses": ["W1"]
    }
    assert create(admin).status_code == 201
    reader = session()
    denied(reader.get("/api/grant-options"))
    assert create_workspace(admin, **BUSINESS_TEMPLATE).status_code == 201
    denied(admin.get("/api/accounts/reader/audit?workspace=OPS-01"))
    denied(post(admin, "accounts/reader/disable", revision=1, workspace_code="OPS-01"))
    denied(post(admin, "accounts/reader/grants?workspace=OPS-01", revision=1,
                workspace_code="DEMO", roles=["finance"]))
    assert "save" not in reader.get("/api/session").json()["actions"]
    assert reader.get("/api/shops").status_code == 200


def test_warehouse_missing_mapping_and_role_revocation(admin):
    assert create(admin, roles=["admin", "finance"], warehouses=[PAIR]).status_code == 201
    reader = session()
    denied(reader.get("/api/warehouses/US-01/W1"))
    assert change(admin, roles=["viewer"]).status_code == 200
    denied(create(reader, "second"))
    denied(reader.get("/api/grant-options"))
    assert reader.get("/api/session").json()["actions"] == ["read"]
    assert not User.objects.filter(username="second").exists()


def test_539_malformed_workspace_is_not_ignored(admin):
    denied(create(admin, workspace_code=["OPS-01"]))
    assert not User.objects.filter(username="reader").exists()


def test_540_no_old_identity_label_after_admin_revoke(admin):
    assert post(admin, "accounts/admin/grants", revision=1, shop_codes=["US-02"]).status_code == 200
    assert post(admin, "accounts/admin/grants", revision=2, shop_codes=[]).status_code == 200
    assert "US-02" not in admin.get("/api/session").content.decode()


def test_539_invalid_roles_and_foreign_membership_fail_closed(admin):
    assert create(admin).status_code == 201
    reader = session()
    WorkspaceMembership.objects.filter(account__user__username="reader").update(role="planner")
    denied(reader.get("/api/summary"))
    denied(reader.get("/api/session"))


def test_538_missing_mapping_does_not_return_totals(admin):
    assert create(admin, warehouses=[PAIR]).status_code == 201
    denied(session().get("/api/warehouses"))


def test_539_direct_action_checks_and_replacement(admin):
    from accounts.services import require_action, RoleNotPermitted

    assert create(admin, roles=["admin"]).status_code == 201
    member = WorkspaceMembership.objects.get(account__user__username="reader")
    with pytest.raises(RoleNotPermitted, match="财务"):
        require_action(member, "save")
    assert change(admin, roles=["finance"]).status_code == 200
    member.refresh_from_db()
    require_action(member, "save")
    with pytest.raises(RoleNotPermitted, match="管理"):
        require_action(member, "manage")


def test_542_creation_requires_explicit_workspace(admin):
    response = post(admin, "accounts", username="reader", password=PASSWORD,
                    roles=["viewer"], shop_codes=["US-01"])
    assert response.status_code == 400
    assert not User.objects.filter(username="reader").exists()


def test_542_grant_change_records_controlled_reason(admin):
    assert create(admin).status_code == 201
    assert change(admin, roles=["finance"], reason="role_change").status_code == 200
    assert audit(admin)[-1]["reason"] == "role_change"
