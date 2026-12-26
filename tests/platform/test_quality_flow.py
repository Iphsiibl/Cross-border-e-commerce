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


@pytest.mark.parametrize("field", ["scope", "basis", "currency", "amount", "line_no"])
def test_incomplete_candidate_cannot_bypass_linked_manual_cost(writer, field):
    assert write(writer).status_code == 201
    orders = source("orders", "json")
    proposal = post(writer, ROOT + "/preview", **orders).json()
    assert post(writer, ROOT + "/confirm", **orders, links=[1], token=proposal["token"]).status_code == 201
    complete = cost("ERP 合成文件", "1450")
    rows = json.loads(b64decode(complete["content"]))
    rows[0][field] = None
    body = dict(complete, content=b64encode(json.dumps(rows).encode()).decode())
    report = post(writer, ROOT + "/preview", **body).json()
    if field in ("amount", "line_no"):
        assert not report["blocked"]
        assert post(writer, ROOT + "/confirm", **body, token=report["token"]).status_code == 201
        body = complete
        report = post(writer, ROOT + "/preview", **body).json()
    assert report["blocked"] and "手录成本" in report["rows"][0]["reason"]
    assert post(writer, ROOT + "/confirm", **body, token=report["token"], reason="补齐").status_code == 400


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
    adopted, = writer.get(ROOT, dict(SCOPE, source="合成 ERP 回放")).json()["items"]
    assert adopted["candidate_source"] == "合成 ERP 回放"
    assert adopted["candidate_record_id"] == "O1-cost"
    assert now["cases"][0]["successor_id"] == adopted["id"]
    assert now["cases"][0]["decided_by"] and now["cases"][0]["decided_at"]
    exported = writer.get(ROOT + "/export", dict(SCOPE, kind="fees")).content.decode("utf-8-sig")
    assert "candidate_source" in exported and "合成 ERP 回放" in exported


def test_cost_first_and_equal_amount_then_correction(writer):
    assert write(writer).status_code == 201
    seed(writer, cost("合成 ERP 文件", "1450"))
    data = source("orders", "json")
    report = post(writer, ROOT + "/preview", **data).json()
    assert report["blocked"] and "手录成本" in report["rows"][0]["reason"]
    assert post(writer, ROOT + "/confirm", **data, token=report["token"], links=[1]).status_code == 400
    fixed = cost("合成 ERP 文件", "1400")
    report = post(writer, ROOT + "/preview", **fixed).json()
    assert post(writer, ROOT + "/confirm", **fixed, token=report["token"], reason="合成单据").status_code == 201
    report = post(writer, ROOT + "/preview", **data).json()
    assert post(writer, ROOT + "/confirm", **data, token=report["token"], links=[1]).status_code == 201
    mismatch = cost("合成 ERP 文件", "1450")
    report = post(writer, ROOT + "/preview", **mismatch).json()
    assert report["blocked"] and report["rows"][0]["resolution"] == "review"
    assert post(writer, ROOT + "/confirm", **mismatch, token=report["token"], reason="更正").status_code == 400
    assert post(writer, QUALITY + "/review", **mismatch, token=report["token"], line=1).status_code == 200
    assert read(writer)["cases"][0]["state"] == "pending"


def test_moving_linked_order_or_fee_rechecks_manual_cost(writer):
    assert write(writer).status_code == 201
    data = source("orders", "json")
    report = post(writer, ROOT + "/preview", **data).json()
    assert post(writer, ROOT + "/confirm", **data, token=report["token"], links=[1]).status_code == 201

    def move(body):
        rows = json.loads(b64decode(body["content"]))
        rows[0]["line_no"] = "002"
        return dict(body, content=b64encode(json.dumps(rows).encode()).decode())

    fee = cost("合成 ERP 文件", "1450")
    seed(writer, move(fee))
    for candidate in (move(data), fee):
        report = post(writer, ROOT + "/preview", **candidate).json()
        assert report["blocked"] and "手录成本" in report["rows"][0]["reason"]
        assert post(writer, ROOT + "/confirm", **candidate, token=report["token"], reason="更正行号").status_code == 400


@pytest.mark.django_db(transaction=True)
def test_scheduled_scan_and_v12_backup(writer, settings, monkeypatch):
    from test_import_backup import v12_snapshot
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
        bid = v12_snapshot(monkeypatch)["id"]
        report = archive.inspect(bid)
        assert report["versions"]["app"] == "V1.2/T-705"
        archive.restore(bid, report["digest"])
        assert read(signed_in())["scans"] == [result]


def test_quality_denies_foreign_shop_and_identity(writer):
    assert writer.get(QUALITY, dict(SCOPE, shop="US-03")).status_code == 403
    assert writer.get(QUALITY, dict(SCOPE, actor="admin")).status_code in (400, 403)
    assert writer.get(QUALITY, dict(SCOPE, period="2026-13")).status_code == 400
