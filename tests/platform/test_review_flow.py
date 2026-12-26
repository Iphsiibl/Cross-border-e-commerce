"""真实导入、授权复核、导出和备份升级。"""
from io import BytesIO

import pytest
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder
from openpyxl import load_workbook

from backup import archive
from test_import_backup import folder
from test_period_flow import ROOT, inputs, seed
from test_records import manager, post, signed_in, writer

pytestmark = pytest.mark.django_db
SHOP = {"shop": "US-01"}


def test_review_and_export_permissions_and_backup(folder, writer):
    seed(writer)
    item = post(writer, ROOT, **inputs(writer)).json()
    base = f"{ROOT}/{item['id']}"
    reader = signed_in("reader")
    review = base + "/review"
    assert reader.get(review, SHOP).status_code == 200
    assert signed_in("other").get(review, SHOP).status_code == 403
    ref = item["settlement"]["differences"][0]["refs"][1]
    claim = dict(**SHOP, action="claim", revision=0, ref=ref)
    assert post(reader, review, **claim).status_code == 403
    assert post(writer, review, **claim, actor="other").status_code == 400
    state = post(writer, review, **claim).json()
    assert state["revision"] == 1 and state["items"][0]["state"] == "claimed"
    assert post(writer, review, **claim).status_code == 409
    locked = post(writer, review, **SHOP, action="lock", revision=1, previous_id=None, confirm=True).json()
    assert locked["locked"] and locked["analysis"] == state["analysis"]
    export = base + "/export"
    args = dict(**SHOP, fmt="xlsx")
    assert reader.get(export, args).status_code == 403
    for extra in [dict(fields="actor"), dict(sheet="summary"), dict(fmt="pdf"),
                  dict(fmt="csv", sheet="secrets"), dict(fmt=["csv", "xlsx"])]:
        assert writer.get(export, args | extra).status_code == 400
    result = writer.get(export, args)
    assert result.status_code == 200 and "no-store" in result["Cache-Control"]
    assert len(load_workbook(BytesIO(result.content)).sheetnames) == 5
    assert writer.get(export, dict(**SHOP, fmt="csv", sheet="summary")).content.startswith(b"\xef\xbb\xbf")
    snapshot = archive.create("manual")
    info = archive.inspect(snapshot["id"])
    assert info["versions"] == archive.versions()
    with transaction.atomic():
        archive.restore(snapshot["id"], info["digest"])
    from periods.review.models import ReviewEvent
    assert ReviewEvent.objects.get(action="lock").analysis == state["analysis"]


def test_previous_period_tables_accepted_only_before_migration(folder, monkeypatch):
    names = [t for t in connection.introspection.table_names() if not t.startswith(("review_", "domains_", "sourcing_", "market_", "campaigns_", "care_"))]
    with monkeypatch.context() as patch, transaction.atomic():
        patch.setattr(connection.introspection, "table_names", lambda *a, **kw: names)
        with pytest.raises(archive.BackupError):
            archive.create("before_upgrade")
        MigrationRecorder.Migration.objects.filter(app__in=["review", "domains", "sourcing", "market", "campaigns", "care"]).delete()
        saved = archive.create("before_upgrade")
        transaction.set_rollback(True)
    assert archive.inspect(saved["id"])["versions"]["app"] == "V1.3/T-801"


def test_partial_fee_through_import_review_and_lock(writer):
    from test_import_ledger import package

    seed(writer)
    original = post(writer, ROOT, **inputs(writer)).json()
    fee = next(row for row in original["rows"] if row["record_id"] == "O2-ad_fee")
    body = package("fees", rows=[dict(fee["values"], scope="全店")])
    preview = post(writer, "/api/imports/preview", **body).json()
    assert post(writer, "/api/imports/confirm", **body, token=preview["token"],
                reason="更正为全店广告费", links=[]).status_code == 201
    snapshot = post(writer, ROOT, **inputs(writer)).json()
    ref = snapshot["profit"]["unallocated"][0]["id"]
    path = f"{ROOT}/{snapshot['id']}/review"
    data = dict(**SHOP, action="allocate", ref=ref, amount="2.305", rule="广告凭证 A", reason="可归属部分")
    assert post(writer, path, **dict(data, amount="10.01"), revision=0).status_code == 400
    result = post(writer, path, **data, revision=0).json()
    line = next(row for row in result["analysis"]["fees"] if row["ref"] == ref)
    assert (line["original"], line["allocated"], line["unallocated"]) == ("10", "2.305", "7.695")
    frozen = post(writer, path, **SHOP, action="lock", revision=1, confirm=True, previous_id=None).json()
    assert frozen["locked"] and frozen["analysis"] == result["analysis"]
    assert post(writer, path, **data, revision=2).status_code == 409
    assert writer.get(path, SHOP).json() == frozen
