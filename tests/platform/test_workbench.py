"""ACC-544～547、551：工作台按有效会话和店铺判定，通知仅落本机。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import connections
from django.test import Client

from accounts.models import WorkspaceMembership
from audit.models import AuthorizationEvent
from platform_scenarios import BUSINESS_TEMPLATE, admin_client, create_workspace, login
from workspaces.models import Shop, Workspace

pytestmark = pytest.mark.django_db
BOARD = "/api/workbench"
PASSWORD = "Poppy-8736-Synthetic"


@pytest.fixture
def admin(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    return admin_client()


def post(client, path, **data):
    return client.post(path, data, content_type="application/json")


def denied(response):
    assert response.status_code == 403, response.content
    assert set(response.json()) == {"code", "detail"}


def reader(name="staff"):
    client = Client()
    assert login(client, name, PASSWORD).status_code == 200
    return client


@pytest.fixture
def staff(admin):
    workspace = Workspace.objects.get(code="DEMO")
    Shop.objects.create(workspace=workspace, code="US-02", display_name="第二店",
                        site="US", currency="USD", timezone="America/Los_Angeles")
    for name in ("staff", "other"):
        assert post(admin, "/api/accounts", username=name, password=PASSWORD,
                    workspace_code="DEMO", role="finance",
                    shop_codes=["US-01", "US-02"]).status_code == 201
    return reader()


def publish(code="US-01", event="saved:1"):
    from workbench.services import publish_notification

    return publish_notification(
        member=WorkspaceMembership.objects.get(account__user__username="staff"),
        shop=Shop.objects.get(workspace__code="DEMO", code=code),
        event_key=event, kind="saved", record_id="O1",
    )


def test_544_empty_and_no_manual_notification_route(admin):
    assert Client().get(BOARD).status_code == 401
    response = admin.get(BOARD)
    assert response.status_code == 200
    assert response.json() == {
        "shop": None, "shops": [], "recent": [], "incomplete": [],
        "failures": [], "notifications": [],
    }
    assert response["Cache-Control"] == "no-store"
    assert post(admin, BOARD + "/notifications", title="手工发送").status_code in (404, 405)
    denied(post(admin, BOARD + "/scope", shop="US-01"))
    assert admin.get(BOARD).json()["shop"] is None


def test_545_old_links_and_revocation(admin, staff):
    first = publish()
    second = publish("US-02", "saved:2")
    link = BOARD + f"/notifications/{first.pk}"
    assert staff.get(link).status_code == 200
    denied(reader("other").get(link))
    denied(staff.get(BOARD + "?workspace=OTHER"))
    denied(staff.get(BOARD + "?shop=US-02"))
    denied(post(staff, BOARD + "/scope", shop="OTHER"))
    assert staff.get(BOARD).json()["shop"] == "US-01"
    current = post(staff, BOARD + "/scope", shop="US-02", role="admin").json()
    assert current["shop"] == "US-02"
    assert [item["id"] for item in current["notifications"]] == [second.pk]
    denied(staff.get(link))
    denied(post(staff, link + "/read"))
    denied(staff.get(BOARD + "?shop=US-01"))
    assert post(admin, "/api/accounts/staff/grants", revision=1, shop_codes=["US-01"]).status_code == 200
    denied(staff.get(BOARD + f"/notifications/{second.pk}"))
    denied(post(staff, BOARD + "/scope", shop="US-02"))
    assert post(staff, BOARD + "/scope", shop="US-01").status_code == 200
    assert staff.get(link).json()["read"] is False


def test_546_failures_project_only_safe_admin_audit_in_this_workspace(admin, staff):
    assert create_workspace(admin, **BUSINESS_TEMPLATE).status_code == 201
    denied(admin.get(BOARD + "?workspace=OPS-01"))
    demo = Workspace.objects.get(code="DEMO")
    business = Workspace.objects.get(code="OPS-01")
    for workspace, success, reason in (
        (demo, False, "invalid_input"), (demo, True, "ok"), (business, False, "invalid_input"),
        (demo, False, "Traceback private-data"), (demo, False, "role_not_permitted"),
    ):
        AuthorizationEvent.objects.create(
            workspace=workspace, actor="admin", object_id="staff", action="change",
            success=success, reason=reason,
        )
    rows = admin.get(BOARD).json()["failures"]
    assert [item["reason"] for item in rows] == ["授权被拒绝", "操作未完成", "输入不合法"]
    assert all(set(row) == {"id", "time", "reason"} for row in rows)
    assert admin.get(BOARD).json()["failures"] == rows
    assert staff.get(BOARD).json()["failures"] == []


@pytest.mark.django_db(transaction=True)
def test_547_persistence_idempotence_and_local_only(staff, monkeypatch):
    import socket
    from workbench.models import Notification

    def offline(*args, **kwargs):
        pytest.fail("不允许外部服务调用")

    monkeypatch.setattr(socket, "create_connection", offline)
    item = publish()
    assert publish().pk == item.pk
    assert Notification.objects.count() == 1
    link = BOARD + f"/notifications/{item.pk}"
    row = staff.get(link).json()
    assert row["read"] is False and row["target"] == "#record/O1"
    assert set(row) == {"id", "title", "read", "target", "time"}
    connections.close_all()
    assert reader().get(BOARD).json()["notifications"] == [row]
    assert post(staff, link + "/read").json()["read"] is True
    item.refresh_from_db()
    read_at = item.read_at
    assert read_at is not None
    assert post(staff, link + "/read").json()["read"] is True
    item.refresh_from_db()
    assert item.read_at == read_at
    connections.close_all()
    assert reader().get(link).json()["read"] is True


def test_547_operations_notices_only_for_managers(admin, staff):
    from workbench.services import publish_notification

    member = WorkspaceMembership.objects.get(account__user__username="admin")
    publish_notification(member=member, event_key="backup:7", kind="backup_failed")
    publish_notification(member=member, event_key="trace:8", kind="trace_degraded")
    assert [row["target"] for row in admin.get(BOARD).json()["notifications"]] == [
        "#operations", "#backup",
    ]
    assert staff.get(BOARD).json()["notifications"] == []
    with pytest.raises(ValueError):
        publish_notification(member=member, event_key="fake", kind="manual")
    with pytest.raises(ValueError):
        publish_notification(member=member, event_key="saved", kind="saved", record_id="O1")


@pytest.mark.django_db(transaction=True)
def test_551_independent_sessions_and_simultaneous_publication(staff):
    clients = [staff, reader()]
    barrier = Barrier(2)

    def worker(index):
        try:
            barrier.wait(timeout=15)
            event = publish()
            barrier.wait(timeout=15)
            result = post(clients[index], BOARD + "/scope", shop=f"US-0{index + 1}")
            assert result.status_code == 200
            return event.pk, result.json()["shop"]
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(worker, [0, 1]))
    assert outcomes[0][0] == outcomes[1][0]
    assert [o[1] for o in outcomes] == ["US-01", "US-02"]
    states = [client.get(BOARD).json() for client in clients]
    assert [state["shop"] for state in states] == ["US-01", "US-02"]
    assert [len(state["notifications"]) for state in states] == [1, 0]


def test_545_546_scope_audit_uses_current_member_and_previous_authorized_shop(staff):
    denied(post(staff, BOARD + "/scope", shop="private-unknown"))
    rows = staff.get(BOARD).json()["failures"]
    assert [row["reason"] for row in rows] == ["缺少店铺授权"]
    assert reader("other").get(BOARD).json()["failures"] == []
    assert post(staff, BOARD + "/scope", shop="US-02").json()["failures"] == []
    assert post(staff, BOARD + "/scope", shop="US-01").json()["failures"] == rows

    from workbench.models import ScopeEvent
    events = ScopeEvent.objects.order_by("id")
    assert list(events.values_list("actor", "member__account__user__username", "success")) == [
        ("staff", "staff", False), ("staff", "staff", True), ("staff", "staff", True)
    ]
    assert "private-unknown" not in str(list(events.values()))


def test_545_scope_audit_write_failure_preserves_previous_selection(staff, monkeypatch):
    from django.db import DatabaseError
    from workbench.models import ScopeEvent

    def fail(*args, **kwargs):
        raise DatabaseError("private-error")

    monkeypatch.setattr(ScopeEvent, "save", fail)
    response = post(staff, BOARD + "/scope", shop="US-02")
    assert response.status_code == 503
    assert b"private-error" not in response.content
    assert staff.get(BOARD).json()["shop"] == "US-01"


def test_547_out_of_range_even_for_very_large_notification_ids(staff):
    denied(staff.get(BOARD + "/notifications/" + "9" * 32))
