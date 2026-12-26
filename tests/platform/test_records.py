"""FR-091 合成订单，工作台当前版本最多各 10 条，历史保留所有版本。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import DatabaseError, connections
from django.test import Client

from platform_scenarios import BUSINESS_TEMPLATE, admin_client, create_workspace, login
from workbench.models import Notification
from workspaces.models import Shop, Workspace

pytestmark = pytest.mark.django_db
API = "/api/records"
BOARD = "/api/workbench"
PASSWORD = "T605-Blue-Quartz"
O1 = dict(
    source_id="O1-001", order_id="O1", sku="A-01", as_of="2026-11-10",
    sales="1000", discount="50", received="950", refund="100", cost="1400",
    cost_currency="CNY", platform_fee="120", fulfillment_fee="80", ad_fee="150",
    rate="7", rate_date="2026-11-10", rate_source="DEMO-FX", rate_version="FX1",
)


def post(client, path, **payload):
    return client.post(path, payload, content_type="application/json")


def write(client, suffix="", shop="US-01", **changes):
    return post(client, API + suffix, shop=shop, inputs={**O1, **changes})


def signed_in(username="finance"):
    client = Client()
    assert login(client, username, PASSWORD).status_code == 200
    return client


@pytest.fixture
def manager(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    admin = admin_client()
    demo = Workspace.objects.get(code="DEMO")
    Shop.objects.create(workspace=demo, code="US-02", display_name="第二店",
                        site="US", currency="USD", timezone="America/Los_Angeles")
    for name, role, shops in (
        ("finance", "finance", ["US-01", "US-02"]), ("peer", "finance", ["US-01"]),
        ("reader", "viewer", ["US-01"]), ("other", "finance", ["US-02"]),
    ):
        assert post(admin, "/api/accounts", username=name, password=PASSWORD, role=role,
                    workspace_code="DEMO", shop_codes=shops).status_code == 201
    return admin


@pytest.fixture
def writer(manager):
    return signed_in()


def denied(response):
    assert response.status_code == 403, response.content
    assert set(response.json()) == {"code", "detail"}


@pytest.mark.django_db(transaction=True)
def test_552_553_561_preview_restart_and_immutable_evidence(writer, settings):
    preview = write(writer, "/preview", source_id="")
    assert preview.status_code == 200, preview.content
    from records.models import Record, RecordEvent
    result = preview.json()["result"]
    assert (result["net_sales"], result["contribution_profit"], result["contribution_rate"]) == (
        "850.00", "300.00", "35.29%"
    )
    assert result["rule_version"] and result["scopes"] and result["deduction_table"]
    assert write(writer, "/preview", order_id="unsaved").status_code == 200
    assert not Record.objects.exists() and not RecordEvent.objects.exists()
    assert not Notification.objects.exists()
    saved = write(writer)
    assert saved.status_code == 201
    row = saved.json()
    assert row["result"] == result and row["inputs"] == O1
    assert row["shop"] == "US-01" and row["workspace"] == "DEMO" and row["source"] == "演示"
    assert row["version"] == 1 and row["previous_id"] is None and row["status"] == "已保存"
    assert row["event"]["actor"] == row["event"]["username"] == "finance"
    assert row["event"]["action"] == "save" and row["event"]["object_id"] == row["id"]
    assert row["event"]["success"] and row["event"]["reason"] and row["event"]["time"]
    connections.close_all()
    settings.SESSION_BOOT_ID = "new-boot"
    settings.FUTURE_RATE = "6.5"
    assert writer.get(API).status_code == 401
    fresh = signed_in()
    assert fresh.get(API, {"shop": "US-01"}).json() == {"items": [row], "total": 1}
    assert fresh.get(f"{API}/{row['id']}?shop=US-01").json() == row
    assert fresh.get(API, {"shop": "US-01", "order_id": "unsaved"}).json()["total"] == 0


def test_554_556_560_fill_missing_and_filter_history(writer):
    saved = write(writer, rate_source="")
    assert saved.status_code == 201
    first = saved.json()
    assert first["status"] == "待补" and first["result"]["missing"]
    assert first["result"]["contribution_profit"] is first["result"]["contribution_rate"] is None
    board = writer.get(BOARD).json()
    assert board["recent"] == board["incomplete"] and board["recent"][0]["id"] == first["id"]
    updated = write(writer, f"/{first['id']}/revise")
    assert updated.status_code == 201
    second = updated.json()
    assert second["version"] == 2 and second["previous_id"] == first["id"]
    assert second["status"] == "已保存" and second["event"]["action"] == "revise"
    for row in [first, second]:
        filtered = writer.get(API, dict(shop="US-01", order_id="O1", as_of="2026-11-10",
                                        status=row["status"]))
        assert filtered.json() == {"items": [row], "total": 1}
    for key, val in (("order_id", "missing"), ("as_of", "2026-11-12")):
        assert writer.get(API, {"shop": "US-01", key: val}).json()["total"] == 0
    for key, val in (("as_of", "2026-14-33"), ("status", "修订")):
        assert writer.get(API, {"shop": "US-01", key: val}).status_code == 400
    board = writer.get(BOARD).json()
    assert board["incomplete"] == [] and board["recent"][0]["contribution_profit"] == "300.00"
    assert board["notifications"][0]["target"] == f"#record/{second['id']}"
    assert len(board["notifications"]) == 2 and not board["notifications"][0]["read"]


@pytest.mark.parametrize("model", ["Record", "RecordEvent", "Notification"])
def test_555_558_rollback_and_safe_failures(writer, model, monkeypatch):
    from records.models import Record, RecordEvent

    def fail(*args, **kwargs):
        raise DatabaseError("Traceback-private-data")

    monkeypatch.setattr({"Record": Record, "RecordEvent": RecordEvent, "Notification": Notification}[model],
                        "save", fail)
    response = write(writer)
    assert response.status_code == 503
    assert set(response.json()) == {"code", "detail"}
    assert b"private-data" not in response.content
    assert not Record.objects.exists() and not RecordEvent.objects.filter(success=True).exists()
    assert not Notification.objects.exists()
    board = writer.get(BOARD).json()
    assert board["recent"] == board["incomplete"] == []
    if model != "RecordEvent":
        assert len(board["failures"]) == 1 and "private-data" not in str(board["failures"])


def test_559_authorization_uses_session_workspace_and_selected_shop(manager, writer):
    assert Client().get(API).status_code == 401
    denied(write(manager))
    saved = write(writer)
    assert saved.status_code == 201
    row = saved.json()
    path = f"/{row['id']}"
    viewer = signed_in("reader")
    assert viewer.get(API + path, {"shop": "US-01"}).json() == row
    assert viewer.get(API, {"shop": "US-01"}).json() == {"items": [row], "total": 1}
    denied(post(viewer, API, inputs=O1, shop="US-01", role="finance"))
    denied(write(viewer, path + "/revise", sales="2000"))
    denied(write(viewer, "/preview"))
    denied(signed_in("other").get(API + path, {"shop": "US-02"}))
    assert create_workspace(manager, **BUSINESS_TEMPLATE).status_code == 201
    assert post(manager, "/api/accounts", username="biz", password=PASSWORD, role="viewer",
                workspace_code="OPS-01", shop_codes=["US-02"]).status_code == 201
    biz = signed_in("biz")
    denied(biz.get(API + path, {"shop": "US-02"}))
    denied(biz.get(API, {"shop": "US-01", "workspace_code": "DEMO"}))
    assert biz.get(API, {"shop": "US-02"}).json() == {"items": [], "total": 0}
    denied(writer.get(API + "?shop=US-01&shop=US-02"))
    denied(write(writer, shop="US-02"))
    assert post(writer, BOARD + "/scope", shop="US-02").status_code == 200
    denied(writer.get(API + path, {"shop": "US-01"}))
    denied(write(writer, path + "/revise", shop="US-02"))
    assert writer.get(BOARD).json()["recent"] == []
    assert write(writer, shop="US-02").status_code == 201
    assert len(writer.get(BOARD).json()["recent"]) == 1
    assert post(manager, "/api/accounts/finance/grants", revision=1, shop_codes=["US-01"]).status_code == 200
    denied(writer.get(API, {"shop": "US-02"}))
    denied(write(writer, shop="US-02"))


def test_549_550_demo_provenance_is_server_controlled(manager):
    assert manager.get("/api/demo/identities").status_code == 200
    assert post(manager, "/api/demo/identity", username="demo-operator").status_code == 200
    response = post(manager, API, shop="US-01", inputs=O1, actor="spoof", source="business")
    assert response.status_code == 201
    row = response.json()
    assert row["event"]["actor"] == "admin" and row["event"]["username"] == "demo-operator"
    assert row["source"] == row["event"]["source"] == "演示"
    assert "approval" not in row


def test_553_560_input_boundary_deduplication_and_conflict(writer):
    for invalid in ({"source_id": ""}, {"order_id": " "}, {"sku": ""}, {"as_of": "bad"},
                    {"sales": 1000}, {"sales": "bad"}, {"password": "private-data"}):
        result = write(writer, **invalid)
        assert result.status_code == 400 and b"private-data" not in result.content
    board = writer.get(BOARD).json()
    assert len(board["failures"]) == 7 and "private-data" not in str(board)
    assert board["recent"] == board["incomplete"] == []
    first = write(writer)
    assert first.status_code == 201
    repeated = write(writer)
    assert repeated.status_code == 200 and repeated.json() == first.json()
    changed = write(writer, sales="1200")
    assert changed.status_code == 409 and changed.json()["reload_id"] == first.json()["id"]
    assert write(writer, f"/{first.json()['id']}/revise", source_id="wrong").status_code == 400
    assert write(writer, source_id="O1-002", sales="1100").status_code == 201
    board = writer.get(BOARD).json()
    assert [r["contribution_profit"] for r in board["recent"]] == ["400.00", "300.00"]
    assert len(board["notifications"]) == 2
    assert writer.get(API, {"shop": "US-01"}).json()["total"] == 2


@pytest.mark.django_db(transaction=True)
def test_557_parallel_creates_and_revisions_have_one_winner_and_reload(writer):
    from records.models import Record, RecordEvent

    clients = [writer, signed_in("peer")]
    barrier = Barrier(2)

    def race(index, path):
        try:
            barrier.wait(timeout=15)
            changes = {"sales": str(1200 + index)} if path else {}
            response = write(clients[index], path, **changes)
            return response.status_code, response.json()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        created = list(pool.map(race, (0, 1), ("", "")))
        assert sorted(code for code, _ in created) == [200, 201]
        assert created[0][1] == created[1][1]
        first = created[0][1]
        path = f"/{first['id']}/revise"
        changes = dict(pool.map(race, (0, 1), (path, path)))
    assert sorted(changes) == [201, 409]
    assert changes[409]["reload_id"] == changes[201]["id"] and changes[409]["detail"]
    assert Record.objects.count() == RecordEvent.objects.filter(success=True).count() == 2
    assert RecordEvent.objects.filter(success=False).count() == 1
    assert Notification.objects.count() == 2
    assert writer.get(f"{API}/{first['id']}", {"shop": "US-01"}).json() == first

def test_557_560_rejection_names_only_the_authorized_earlier_version(writer):
    first = write(writer).json()
    path = f"/{first['id']}/revise"
    assert write(writer, path, sales="1200").status_code == 201
    assert write(writer, path, sales="1300").status_code == 409
    failure = writer.get(BOARD).json()["failures"][0]
    assert failure["action"] == "revise" and failure["object_id"] == first["id"]
    denied(write(writer, "/999999/revise", sales="invalid"))
    assert len(writer.get(BOARD).json()["failures"]) == 1


def test_559_rechecks_role_under_write_lock(writer, monkeypatch):
    from accounts import services
    from records.models import Record

    original = services.session_scope
    def revoke_after_initial_check(request, requested_codes):
        scope = original(request, requested_codes)
        if not hasattr(request, "platform_scope"):
            type(scope.membership).objects.filter(pk=scope.membership.pk).update(role="viewer")
        return scope

    monkeypatch.setattr(services, "session_scope", revoke_after_initial_check)
    denied(write(writer))
    assert not Record.objects.exists() and not Notification.objects.exists()


def test_552_555_steps_for_tracing_preview_then_save(writer, monkeypatch):
    from records import services

    steps = []
    def watch(step):
        original = getattr(services, step)
        def observed(*args, **kwargs):
            steps.append(step)
            return original(*args, **kwargs)
        monkeypatch.setattr(services, step, observed)

    sequence = ["authorize", "validate", "calculate", "present", "persist", "audit"]
    for step in sequence:
        watch(step)
    assert write(writer, "/preview").status_code == 200
    assert steps == sequence[:4]
    steps.clear()
    assert write(writer).status_code == 201
    assert steps == sequence
