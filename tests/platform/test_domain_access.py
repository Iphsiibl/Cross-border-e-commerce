"""M2 业务岗位和平台身份分离。按当前店铺复核授权，保留配置历史。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import connections, transaction
from django.db.migrations.recorder import MigrationRecorder

from accounts.models import WorkspaceMembership
from backup import archive
from test_import_backup import folder
from test_records import manager, post, signed_in

pytestmark = pytest.mark.django_db(transaction=True)
SCOPE = {"shop": "US-01"}
DUTIES = "/api/duties"
SUPPLY = "/api/domains/supply"
WAREHOUSES = ["CN", "OVERSEAS", "FBA"]


def assign(admin, user, roles, version=0, warehouses=WAREHOUSES):
    return post(admin, DUTIES, **SCOPE, username=user, roles=roles, revision=version,
                warehouses=warehouses, reason="演练岗位授权")


def test_roles_are_explicit_and_cannot_be_claimed_by_browsing(manager):
    user = signed_in("finance")
    assert user.get(SUPPLY, SCOPE).status_code == 403
    assert not user.get("/api/domain-options", SCOPE).json()["links"]
    assert manager.get(SUPPLY, SCOPE).status_code == 403
    assert assign(user, "finance", ["planner"]).status_code == 403
    assert assign(manager, "other", ["planner"]).status_code == 403
    assert assign(manager, "finance", ["superuser"]).status_code == 400
    assert assign(manager, "finance", ["planner"], warehouses=[]).status_code == 400
    assert assign(manager, "finance", ["planner"]).status_code == 200
    assert assign(manager, "finance", ["buyer"]).status_code == 409
    book = user.get(SUPPLY, SCOPE)
    assert book.status_code == 200 and book.json()["roles"] == ["planner"]
    assert user.get("/api/domain-options", SCOPE).json()["links"] == {"supply": "供应链"}
    assert book.json()["demo"] and book.json()["warehouses"] == WAREHOUSES
    assert not book.json()["state"]
    assert user.get(SUPPLY, dict(**SCOPE, roles="buyer")).status_code == 400
    assert user.get(SUPPLY, dict(shop="US-02")).status_code == 403
    assert post(user, SUPPLY, **SCOPE, revision=0, action="approve", data={}, key="test", actor="admin").status_code == 400
    assert assign(manager, "finance", [], version=1, warehouses=[]).status_code == 200
    assert user.get(SUPPLY, SCOPE).status_code == 403
    assert user.get(SUPPLY + "/export", SCOPE).status_code == 403


def test_membership_revision_invalidates_stale_assignment(manager):
    assert assign(manager, "peer", ["buyer"]).status_code == 200
    client = signed_in("peer")
    assert client.get(SUPPLY, SCOPE).status_code == 200
    m = WorkspaceMembership.objects.get(account__user__username="peer")
    m.revision += 1
    m.save()
    assert client.get(SUPPLY, SCOPE).status_code == 403


def test_parallel_grants_only_one_winner(manager):
    from platform_helpers import ADMIN_USERNAME
    from platform_scenarios import login
    from platform_helpers import ADMIN_PASSWORD
    from django.test import Client
    users = [Client(), Client()]
    for user in users:
        assert login(user, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    gate = Barrier(2)

    def grant(i):
        try:
            gate.wait(timeout=10)
            return assign(users[i], "peer", [["buyer"], ["planner"]][i]).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(grant, range(2))) == [200, 409]
    assert signed_in("peer").get(SUPPLY, SCOPE).json()["roles"] in (["buyer"], ["planner"])


def test_authorized_zero_minimum_quote_to_partial_receipt(manager):
    assert assign(manager, "finance", ["planner", "buyer"]).status_code == 200
    assert assign(manager, "peer", ["manager"]).status_code == 200
    planner, reviewer = signed_in("finance"), signed_in("peer")
    book = planner.get(SUPPLY, SCOPE).json()
    demo = book["sample"]
    demo["quotes"]["quotes"][0]["moq"] = 0
    for index, action in enumerate(("plan", "quotes", "choose", "review_plan", "draft", "submit", "approve",
                                    "execute", "ship", "receive", "inspect", "stock")):
        user = reviewer if action == "approve" else planner
        payload = dict(**SCOPE, revision=index, action=action, data=demo["plan100" if action == "plan" else action],
                       key=f"act-{index}")
        response = post(user, SUPPLY, **payload)
        assert response.status_code == 200, (action, response.content[:160])
        assert post(user, SUPPLY, **payload).json()["revision"] == index + 1
        assert post(user, SUPPLY, **dict(payload, data={})).status_code == 409
    item, = response.json()["state"]["purchases"]
    assert (item["outstanding"], item["pending"], item["stocked"]) == (40, 5, 55)
    assert reviewer.get(SUPPLY + "/export", SCOPE).status_code == 403
    assert planner.get(SUPPLY + "/export", SCOPE).json()["purchases"] == [item]


def test_pre_m2_layout_and_assignment_recovery(folder, manager, monkeypatch):
    from django.db import connection
    assert assign(manager, "peer", ["planner"]).status_code == 200
    files = [t for t in connection.introspection.table_names() if not t.startswith(("domains_", "sourcing_", "market_", "campaigns_", "care_"))]
    with monkeypatch.context() as patch, transaction.atomic():
        patch.setattr(connection.introspection, "table_names", lambda *a, **kw: files)
        with pytest.raises(archive.BackupError):
            archive.create("before_upgrade")
        MigrationRecorder.Migration.objects.filter(app__in=["domains", "sourcing", "market", "campaigns", "care"]).delete()
        old = archive.create("before_upgrade")
        transaction.set_rollback(True)
    assert archive.inspect(old["id"])["versions"]["app"] == "V1.3/T-802"
    saved = archive.create("manual")
    info = archive.inspect(saved["id"])
    assert assign(manager, "peer", [], version=1, warehouses=[]).status_code == 200
    with transaction.atomic():
        archive.restore(saved["id"], info["digest"])
    assert signed_in("peer").get(SUPPLY, SCOPE).json()["roles"] == ["planner"]
