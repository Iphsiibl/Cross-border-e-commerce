"""跨域引用只按服务端店铺、岗位和快照提供。"""
import pytest
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

from backup import archive
from test_domain_access import assign, SCOPE, SUPPLY
from test_import_backup import folder
from test_period_flow import inputs, ROOT, seed
from test_records import manager, post, signed_in, writer

pytestmark = pytest.mark.django_db
MARKET = "/api/domains/market"
ADS = "/api/domains/campaigns"
NOTICES = "/api/domain-notices"


def test_operations_have_independent_grants_and_shop_scope(manager, writer):
    assert writer.get(MARKET, SCOPE).status_code == 403
    assert assign(manager, "finance", ["operator"], warehouses=[]).status_code == 200
    assert assign(manager, "peer", ["ads_lead"], warehouses=[]).status_code == 200
    peer = signed_in("peer")
    assert peer.get(MARKET, SCOPE).status_code == 403
    assert peer.get(ADS, SCOPE).status_code == 200
    assert writer.get(MARKET, SCOPE).status_code == 200
    assert writer.get(MARKET, {"shop": "US-02"}).status_code == 403
    assert set(writer.get("/api/domain-options", SCOPE).json()["links"]) == {"market", "campaigns"}
    assert writer.get(SUPPLY, SCOPE).status_code == 403
    assert post(writer, ADS, **SCOPE, revision=0, key="bad", action="submit", data={}, links={}).status_code == 400


def test_only_authorized_live_snapshot_refs_are_visible(manager, writer):
    seed(writer)
    snapshot = post(writer, ROOT, **inputs(writer)).json()
    assert assign(manager, "finance", ["operator", "planner"]).status_code == 200
    plan = writer.get(SUPPLY, SCOPE).json()["sample"]["plan100"]
    plan.update(sku="A-01")
    assert post(writer, SUPPLY, **SCOPE, revision=0, key="stock", action="plan", data=plan).status_code == 200
    links = writer.get(ADS, SCOPE).json()["links"]
    assert {row["snapshot_id"] for row in links["profits"]} == {snapshot["id"]}
    assert {row["sku"] for row in links["profits"]} == {r["sku"] for r in snapshot["profit"]["skus"]}
    assert links["inventory"] == [dict(plan_id=1, sku="A-01", as_of=plan["as_of"], available=20, source=plan["source"])]
    assert assign(manager, "finance", ["operator"], version=1, warehouses=[]).status_code == 200
    assert writer.get(ADS, SCOPE).json()["links"]["inventory"] == []
    assert writer.get(ADS, dict(**SCOPE, links="all")).status_code == 400


def test_admin_source_alert_with_no_private_payload(manager, writer):
    from market.models import ResearchBook
    from workspaces.models import Shop
    shop = Shop.objects.get(workspace__code="DEMO", code="US-01")
    ResearchBook.objects.create(shop=shop, state={"alerts": [{"content": "PRIVATE-FIXTURE"}]})
    alerts = manager.get(NOTICES)
    assert alerts.status_code == 200 and alerts.json()["sources"] == 1
    assert "PRIVATE-FIXTURE" not in alerts.content.decode()
    assert writer.get(NOTICES).status_code == 403
    assert manager.get(NOTICES, SCOPE).status_code == 400


def test_research_gate_requires_usd_and_us(manager, writer):
    from workspaces.models import Shop
    assert assign(manager, "finance", ["operator"], warehouses=[]).status_code == 200
    Shop.objects.filter(workspace__code="DEMO", code="US-01").update(currency="EUR")
    assert "market" not in writer.get("/api/domain-options", SCOPE).json()["links"]
    assert writer.get(MARKET, SCOPE).status_code == 403


def test_actionable_public_error_does_not_echo_private_input(manager, writer):
    assert assign(manager, "finance", ["operator"], warehouses=[]).status_code == 200
    sample = writer.get(ADS, SCOPE).json()["sample"]
    report = sample["report"]
    report["rows"][0]["spend"] = "PRIVATE-FIXTURE"
    bad = post(writer, ADS, **SCOPE, action="report", data=report, key="test", revision=0)
    assert bad.status_code == 400 and "广告金额" in bad.json()["detail"]
    assert "PRIVATE-FIXTURE" not in bad.content.decode()
    assert writer.get(ADS, SCOPE).json()["revision"] == 0


def test_supply_version_before_upgrade(folder, monkeypatch):
    files = [t for t in connection.introspection.table_names() if not t.startswith(("market_", "campaigns_", "care_"))]
    with monkeypatch.context() as patch, transaction.atomic():
        patch.setattr(connection.introspection, "table_names", lambda *a, **kw: files)
        with pytest.raises(archive.BackupError):
            archive.create("before_upgrade")
        MigrationRecorder.Migration.objects.filter(app__in=["market", "campaigns", "care"]).delete()
        saved = archive.create("before_upgrade")
        transaction.set_rollback(True)
    assert archive.inspect(saved["id"])["versions"]["app"] == "V1.4/T-911"


def test_quality_conflict_is_shared_but_concurrent_decisions_never_overwrite(manager, writer):
    for name in ("finance", "peer"):
        assert assign(manager, name, ["operator"], warehouses=[]).status_code == 200
    peer = signed_in("peer")
    demo = writer.get(MARKET, SCOPE).json()["sample"]
    for i, (action, sample) in enumerate([("permit", "permit"), ("collect", "collect"), ("collect", "manual"),
                                         ("run", "full")]):
        assert post(writer, MARKET, **SCOPE, action=action, data=demo[sample],
                    key=sample, revision=i).status_code == 200
    pending = peer.get(MARKET, SCOPE).json()["state"]["reports"][0]
    assert pending["score"] is None and pending["pending"]
    bad = dict(demo["resolve"], record_id=999, reason="PRIVATE-FIXTURE")
    rejected = post(peer, MARKET, **SCOPE, action="resolve", data=bad, key="wrong", revision=4)
    assert rejected.status_code == 400 and "未找到对应记录" in rejected.json()["detail"]
    assert "PRIVATE-FIXTURE" not in rejected.content.decode()
    assert post(peer, MARKET, **SCOPE, action="resolve", data=demo["resolve"], key="first",
                revision=4).status_code == 200
    other = dict(demo["resolve"], record_id=2)
    assert post(writer, MARKET, **SCOPE, action="resolve", data=other, key="second", revision=4).status_code == 409
    result = post(writer, MARKET, **SCOPE, action="run", data=demo["full"], key="rescore", revision=5)
    final = result.json()["state"]
    assert final["reports"][0] == pending and final["reports"][1]["score"] == "73.5"
    assert final["conflicts"][0]["actor"] == "peer"


def test_linked_proposal_rejects_stale_warehouse_authority(manager, writer):
    seed(writer)
    snapshot = post(writer, ROOT, **inputs(writer)).json()
    assert assign(manager, "finance", ["operator", "planner"]).status_code == 200
    plan = writer.get(SUPPLY, SCOPE).json()["sample"]["plan100"]
    plan.update(sku="A-01", as_of="2026-11-30", shipments=[], source="仅限计划员核对的仓库凭证")
    plan["stock"]["FBA"]["transit"] = 0
    assert post(writer, SUPPLY, **SCOPE, revision=0, action="plan", data=plan, key="inv").status_code == 200
    book = writer.get(ADS, SCOPE).json()
    inventory, = book["links"]["inventory"]
    report = book["sample"]["linked_report"]
    assert post(writer, ADS, **SCOPE, revision=0, action="report", data=report, key="report").status_code == 200
    data = dict(book["sample"]["linked_propose"], plan_id=inventory["plan_id"], snapshot_id=snapshot["id"])
    request = dict(**SCOPE, action="propose", data=data, key="proposal", revision=1)
    assert assign(manager, "finance", ["operator"], 1, []).status_code == 200
    assert post(writer, ADS, **request).status_code == 403
    assert assign(manager, "finance", ["operator", "stock_reader"], 2).status_code == 200
    saved = post(writer, ADS, **request)
    assert saved.status_code == 200 and saved.json()["revision"] == 2
    assert assign(manager, "reader", ["ads_lead"], warehouses=[]).status_code == 200
    lead = signed_in("reader").get(ADS, SCOPE).json()
    assert not lead["links"]["inventory"] and plan["source"] not in str(lead["state"])
    assert lead["state"]["proposals"][0]["snapshot_id"] == snapshot["id"]
