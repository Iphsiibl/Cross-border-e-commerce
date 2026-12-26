"""客服仅在合成店铺授权。平台管理员还须独立获准才能抽查。"""
import pytest
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

from backup import archive
from test_domain_access import assign, SCOPE
from test_import_backup import folder
from test_records import manager, post, signed_in, PASSWORD
from test_care_privacy import fixture, RAW, FILE

pytestmark = pytest.mark.django_db
CARE = "/api/domains/care"


def audit_user(manager):
    assert post(manager, "/api/accounts", username="auditor", password=PASSWORD, role="admin",
                workspace_code="DEMO", shop_codes=["US-01"]).status_code == 201
    assert assign(manager, "auditor", ["care_admin"], warehouses=[]).status_code == 200
    return signed_in("auditor")


def test_audit_requires_admin_explicit_role_and_owner_scope(manager):
    assert manager.get(CARE, SCOPE).status_code == 403
    assert assign(manager, "finance", ["care_admin"], warehouses=[]).status_code == 403
    assert post(manager, "/api/duties", username="other", roles=["service"], warehouses=[],
                shop="US-02", revision=0, reason="演练").status_code == 403
    assert assign(manager, "finance", ["service"], warehouses=[]).status_code == 200
    user = signed_in("finance")
    data = user.get(CARE, SCOPE).json()
    assert "service" in data["roles"]
    assert {row["sku"] for row in data["orders"] if row["order"] == "O2"} == {"B-01"}
    assert user.get(CARE + "/export", SCOPE).status_code == 403
    assert post(user, CARE, **SCOPE, action="inspect_care", data={}, key="forged", revision=0).status_code == 403


def test_inspection_is_logged_response_only_and_backup_cannot_resurrect_raw_data(folder, manager):
    from care.models import CareBook
    from workspaces.models import Shop
    auditor = audit_user(manager)
    shop = Shop.objects.get(workspace__code="DEMO", code="US-01")
    CareBook.objects.create(shop=shop, state=fixture())
    request = dict(**SCOPE, action="inspect_care", revision=0, key="review",
                   data=dict(ticket_id=1, order="", reason="授权检查"))
    response = post(auditor, CARE, **request)
    assert response.status_code == 200 and response["Cache-Control"] == "no-store"
    assert RAW in str(response.json()["private"]) and RAW not in str(response.json()["state"])
    assert RAW not in post(auditor, CARE, **request).content.decode()
    assert RAW not in auditor.get(CARE, SCOPE).content.decode()
    saved = archive.create("manual")
    content = archive._read_file(saved["id"])
    assert RAW.encode() not in content and FILE.encode() not in content
    assert RAW in str(CareBook.objects.get(shop=shop).state)
    with transaction.atomic():
        archive.restore(saved["id"], archive.inspect(saved["id"])["digest"])
    restored = CareBook.objects.get(shop=shop)
    assert RAW not in str(restored.state) and restored.revision == 1


def test_previous_operations_upgrade_only(folder, monkeypatch):
    files = [t for t in connection.introspection.table_names() if not t.startswith("care_")]
    with monkeypatch.context() as patch, transaction.atomic():
        patch.setattr(connection.introspection, "table_names", lambda *a, **kw: files)
        with pytest.raises(archive.BackupError):
            archive.create("before_upgrade")
        MigrationRecorder.Migration.objects.filter(app="care").delete()
        saved = archive.create("before_upgrade")
        transaction.set_rollback(True)
    assert archive.inspect(saved["id"])["versions"]["app"] == "V1.5/T-921"


def test_safety_notification_only_visible_to_current_duty(manager):
    from care.models import CareBook
    from workspaces.models import Shop
    state = fixture()
    state["tickets"][0].update(urgent=True, safety_status="pending")
    CareBook.objects.create(shop=Shop.objects.get(workspace__code="DEMO", code="US-01"), state=state)
    user = signed_in("peer")
    assert assign(manager, "peer", ["safety"], warehouses=[]).status_code == 200
    response = user.get("/api/domain-options", SCOPE)
    assert response.json()["urgent"] == 1 and RAW not in response.content.decode()
    assert manager.get("/api/domain-notices").json()["urgent"] == 1
    assert assign(manager, "peer", [], 1, []).status_code == 200
    assert not user.get("/api/domain-options", SCOPE).json()["urgent"]
    assert user.get(CARE, SCOPE).status_code == 403
