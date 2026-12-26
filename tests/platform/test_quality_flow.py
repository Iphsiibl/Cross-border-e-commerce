"""ACC-593 在导入、当前版本和独立进程间核对隔离、历史与授权。"""
from base64 import b64decode, b64encode
from datetime import timedelta
import json
import tempfile

from django.core.management import call_command
from django.utils import timezone
import pytest

from backup import archive
from test_records import manager, post, signed_in, write, writer
from verify_import_stack import source

pytestmark = pytest.mark.django_db
ROOT = "/api/imports"
QUALITY = ROOT + "/quality"
SCOPE = {"shop": "US-01", "period": "2026-11"}


def read(client):
    result = client.get(QUALITY, SCOPE)
    assert result.status_code == 200, result.content
    return result.json()


def cost(label, amount, currency="CNY"):
    data = source("fees", "json")
    row = json.loads(b64decode(data["content"]))[0]
    row.update(amount=amount, currency=currency, basis=label)
    raw = json.dumps([row], ensure_ascii=False).encode()
    return dict(data, source=label, content=b64encode(raw).decode("ascii"))


def seed(writer, data):
    report = post(writer, ROOT + "/preview", **data).json()
    assert not report["blocked"]
    assert post(writer, ROOT + "/confirm", **data, token=report["token"]).status_code == 201


def test_preflight_cost_must_not_bypass_review(writer):
    seed(writer, cost("手工台账", "1400"))
    body = cost("合成 ERP 回放", "1450")
    report = post(writer, ROOT + "/preview", **body).json()
    row, = report["rows"]
    assert report["blocked"] and row["resolution"] == "review"
    assert "unlinked" in {issue["type"] for issue in report["issues"]}
    assert post(writer, ROOT + "/confirm", **body, token=report["token"],
                links=[row["line"]], reason="已知候选").status_code == 400
    assert read(writer)["cases"] == []
    assert post(writer, QUALITY + "/review", **cost("合成 ERP 回放", "1500"),
                token=report["token"], line=row["line"]).status_code == 409
    assert read(writer)["cases"] == []


def test_first_cost_conflicting_with_linked_hand_entry_requires_manual_basis(writer):
    assert write(writer).status_code == 201
    data = source("orders", "json")
    report = post(writer, ROOT + "/preview", **data).json()
    assert post(writer, ROOT + "/confirm", **data, links=[1], token=report["token"]).status_code == 201
    body = cost("合成 ERP 回放", "1500")
    preview = post(writer, ROOT + "/preview", **body).json()
    assert preview["blocked"] and "手录成本" in preview["rows"][0]["reason"]
    seed(writer, cost("手工台账", "1400"))
    preview = post(writer, ROOT + "/preview", **body).json()
    assert preview["blocked"] and preview["rows"][0]["resolution"] == "review"


def test_cost_resolution_records_evidence_and_version(writer):
    seed(writer, source("orders"))
    seed(writer, cost("手工台账", "1400"))
    rule = dict(SCOPE, field="fees.amount", source="合成 ERP 回放", version=0)
    assert post(writer, QUALITY + "/rule", **rule).status_code == 200
    assert post(writer, QUALITY + "/rule", **rule).status_code == 409
    data = cost("合成 ERP 回放", "1450")
    report = post(writer, ROOT + "/preview", **data).json()
    body = dict(data, token=report["token"], line=report["rows"][0]["line"])
    assert post(writer, QUALITY + "/review", **body).status_code == 200
    before = read(writer)
    case, = before["cases"]
    assert (case["state"], case["rule_version"], before["version"]) == ("pending", 1, 2)
    assert case["original_source"] == "手工台账" and case["candidate_source"] == "合成 ERP 回放"
    change = dict(SCOPE, id=case["id"], decision="adopt", reason="合成凭证 D-01")
    reader = signed_in("reader")
    assert read(reader)["version"] == 2
    assert post(reader, QUALITY + "/resolve", **change).status_code == 403
    assert post(writer, QUALITY + "/resolve", **dict(change, reason=" ")).status_code == 400
    assert post(writer, QUALITY + "/resolve", **change).status_code == 200
    now = read(writer)
    assert now["version"] == 3
    assert now["cases"][0]["state"] == "adopted" and now["cases"][0]["reason"] == change["reason"]
    values = []
    for version in (2, 3):
        item, = writer.get(ROOT, dict(SCOPE, version=version, kind="fees")).json()["items"]
        values.append(item["values"]["amount"])
    assert values == ["1400", "1450"]


@pytest.mark.django_db(transaction=True)
def test_scheduled_scan_and_v12_backup(writer, settings):
    seed(writer, cost("手工台账", "1400"))
    before = read(writer)
    assert "unlinked" in {x["type"] for x in before["issues"]}
    now = timezone.now()
    data = dict(SCOPE, scheduled_at=(now - timedelta(seconds=1)).isoformat())
    assert post(writer, QUALITY + "/schedule", **data).status_code == 200
    call_command("sync_worker", once=True)
    result, = read(writer)["scans"]
    assert result["issues"] == before["issues"] and result["version"] == 1
    settings.SECRET_KEY = "local-only-quality-test"
    with tempfile.TemporaryDirectory() as directory:
        settings.PLATFORM_BACKUP_DIR = directory
        bid = archive.create("manual")["id"]
        report = archive.inspect(bid)
        assert report["versions"]["app"] == "V1.2/T-705"
        archive.restore(bid, report["digest"])
        assert read(signed_in())["scans"] == [result]


def test_quality_denies_foreign_shop_and_identity(writer):
    assert writer.get(QUALITY, dict(SCOPE, shop="US-03")).status_code == 403
    assert writer.get(QUALITY, dict(SCOPE, actor="admin")).status_code in (400, 403)
    assert writer.get(QUALITY, dict(SCOPE, period="2026-13")).status_code == 400
