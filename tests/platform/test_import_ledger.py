"""FR-095 导入服务的真实 Django 事务、授权、快照和并发。"""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier

import pytest
from django.contrib.auth import get_user
from django.db import DatabaseError, connections
from django.test import RequestFactory

from accounts.services import session_scope
from imports.samples import FIELDS, sample_file
from platform_scenarios import BUSINESS_TEMPLATE, create_workspace
from test_records import PASSWORD, manager, post, signed_in, write

pytestmark = pytest.mark.django_db(transaction=True)


def request(client):
    req = RequestFactory().post("/api/imports/confirm")
    req.session = client.session
    req.user = get_user(req)
    req.platform_scope = session_scope(req, [])
    return req


def package(kind="orders", fmt="json", rows=None, **options):
    data = sample_file(kind, fmt) if rows is None else json.dumps(rows).encode()
    return dict(shop="US-01", fmt=fmt, filename=f"test.{fmt}", source="合成样例 A", kind=kind,
                period="2026-11", content=base64.b64encode(data).decode()) | options


def confirmation(req, payload, **extra):
    from imports import ledger
    result = ledger.propose(req, payload)
    assert not result["blocked"]
    return {**payload, "token": result["token"], **extra}


def test_585_preview_binds_input_identity_and_permissions(manager):
    from imports import ledger
    from imports.models import Batch, Entry, ImportEvent
    user = request(signed_in())
    assert ledger.history(user, {"shop": "US-01"})["version"] == 0
    data = confirmation(user, package())
    assert not Batch.objects.exists()
    for changed in [{"content": package("fees")["content"]}, {"mapping": {"sku": None}},
                    {"units": {"sales": "cents"}}, {"source": "unknown"}, {"period": "2025-11"},
                    {"sheet": "changed"}, {"token": "forged"}]:
        with pytest.raises(ledger.ImportFailure):
            ledger.commit(user, data | changed)
    with pytest.raises(ledger.ImportFailure):
        ledger.commit(request(signed_in("peer")), data)
    user.platform_scope.membership.shops.clear()
    with pytest.raises(ledger.ImportFailure) as exc:
        ledger.commit(user, data)
    assert exc.value.status == 403
    assert not any(model.objects.exists() for model in (Batch, Entry, ImportEvent))


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "json"])
def test_586_sample_manual_link_lineage_and_exact_values(manager, fmt):
    from imports import ledger
    from imports.models import Batch, Entry, ImportEvent
    client = signed_in()
    manual = write(client).json()
    req = request(client)
    for kind, fields in FIELDS.items():
        payload = package(kind, fmt)
        result = ledger.propose(req, payload)
        links = []
        if kind == "orders":
            row = result["rows"][0]
            assert row["resolution"] == "link" and row["matches"][0]["source"] == "手录"
            with pytest.raises(ledger.ImportFailure):
                ledger.commit(req, payload | {"token": result["token"]})
            links.append(row["line"])
        receipt, status = ledger.commit(req, payload | {"token": result["token"], "links": links})
        assert status == 201 and receipt["count"] == len(result["rows"])
        batch = ledger.history(req, {"shop": "US-01", "batch_id": str(receipt["batch_id"])})
        assert len(batch["items"]) == receipt["count"]
        first = batch["items"][0]
        assert first["line"] == (1 if fmt == "json" else 2)
        assert set(first["values"]) == set(fields)
        assert first["time"] and first["template_version"] and first["observed_at"]
        assert first["actor"] == "finance" and len(first["file_id"]) == 64
        if kind == "orders":
            assert first["manual_id"] == manual["id"] and first["values"]["line_no"] == "001"
    assert Batch.objects.count() == ImportEvent.objects.filter(success=True).count() == 5
    assert Entry.objects.count() == 19
    assert ledger.history(req, {"shop": "US-01"})["version"] == 5
    for kind, count in zip(FIELDS, (2, 8, 1, 4, 4)):
        assert len(ledger.history(req, {"shop": "US-01", "kind": kind})["items"]) == count


def race(requests, confirmations):
    from imports import ledger
    start = Barrier(2)

    def worker(req, payload):
        try:
            start.wait(timeout=10)
            return ledger.commit(req, payload)[1]
        except ledger.ImportFailure as exc:
            return exc.status
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        return sorted(pool.map(worker, requests, confirmations))


def test_587_concurrent_duplicate_and_audit_rollback(manager, monkeypatch):
    from imports import ledger
    from imports.models import Batch, Entry, ImportEvent
    requests = [request(signed_in(name)) for name in ("finance", "peer")]
    confirmations = [confirmation(req, package(filename=f"{i}.json")) for i, req in enumerate(requests)]
    def fail(*args, **kwargs):
        raise DatabaseError("private-internal")
    with monkeypatch.context() as patch:
        patch.setattr(ImportEvent, "save", fail)
        with pytest.raises(ledger.ImportFailure) as exc:
            ledger.commit(requests[0], confirmations[0])
        assert exc.value.status == 503 and "private" not in exc.value.detail
    assert not any(model.objects.exists() for model in (Batch, Entry, ImportEvent))
    assert race(requests, confirmations) == [200, 201]
    assert Batch.objects.count() == ImportEvent.objects.count() == 1 and Entry.objects.count() == 2
    reordered = package(rows=list(reversed(json.loads(sample_file("orders", "json")))))
    outcome, status = ledger.commit(requests[0], confirmation(requests[0], reordered))
    assert status == 200 and outcome["duplicates"] == 2 and not outcome["count"]
    assert Batch.objects.count() == 1


def test_588_finance_only_selected_shop_and_business_isolation(manager):
    from imports import ledger
    viewer = request(signed_in("reader"))
    for client in (request(manager), viewer):
        with pytest.raises(ledger.ImportFailure) as exc:
            ledger.propose(client, package())
        assert exc.value.status == 403
    assert create_workspace(manager, **BUSINESS_TEMPLATE).status_code == 201
    assert post(manager, "/api/accounts", username="business", password=PASSWORD,
                workspace_code="OPS-01", shop_codes=["US-02"], role="finance").status_code == 201
    biz = request(signed_in("business"))
    for kind in FIELDS:
        rows = json.loads(sample_file(kind, "json"))
        for row in rows:
            row["shop"] = "US-02"
            row["renamed"] = row.pop("record_id")
        with pytest.raises(ledger.ImportFailure) as exc:
            ledger.propose(biz, package(kind, rows=rows, source="other", shop="US-02",
                                        mapping={"renamed": "record_id"}))
        assert exc.value.status == 403
    finance = request(signed_in())
    with pytest.raises(ledger.ImportFailure):
        ledger.history(finance, {"shop": "US-02"})
    ledger.commit(finance, confirmation(finance, package()))
    assert len(ledger.history(viewer, {"shop": "US-01", "sku": "A-01", "date": "2026-11-10",
                                      "order_no": "O1", "status": "new"})["items"]) == 1
    with pytest.raises(ledger.ImportFailure) as exc:
        ledger.history(biz, {"shop": "US-02", "batch_id": str(ledger.history(viewer, {"shop": "US-01"})["batches"][0]["id"])})
    assert exc.value.status == 403


def test_589_corrections_immutable_versions_and_stale_tokens(manager):
    from imports import ledger
    from imports.models import Batch, Entry, ImportEvent
    requests = [request(signed_in(name)) for name in ("finance", "peer")]
    req = requests[0]
    stale = confirmation(req, package())
    old, _ = ledger.commit(req, confirmation(req, package("actual")))
    with pytest.raises(ledger.ImportFailure) as exc:
        ledger.commit(req, stale)
    assert exc.value.status == 409
    rows = json.loads(sample_file("actual", "json"))
    rows[2]["amount"] = "100"
    corrected = package("actual", rows=rows)
    changes = [confirmation(r, corrected) for r in requests]
    with pytest.raises(ledger.ImportFailure):
        ledger.commit(req, changes[0])
    assert race(requests, [c | {"reason": "核对退款"} for c in changes]) == [201, 409]
    assert Batch.objects.count() == ImportEvent.objects.count() == 2 and Entry.objects.count() == 5
    filters = {"shop": "US-01", "kind": "actual"}
    def s3(**extra):
        result = ledger.history(req, filters | extra)
        return next(i for i in result["items"] if i["record_id"] == "S3")
    before = s3(version="1")
    assert before["values"]["amount"] == "90" and before == s3(batch_id=str(old["batch_id"]))
    assert s3()["previous_id"] == before["id"]
    assert s3()["values"]["amount"] == "100" and s3()["reason"] == "核对退款"


def test_585_587_cross_source_evidence_does_not_double_count(manager):
    from imports import ledger
    client = signed_in()
    req = request(client)
    assert write(client).status_code == 201
    rows = json.loads(sample_file("orders", "json"))[:1]
    initial = package(rows=rows)
    ledger.commit(req, confirmation(req, initial, links=[1]))
    other = package(rows=[dict(rows[0], record_id="manual-match")], source="其他文件")
    result = ledger.propose(req, other)
    assert not result["blocked"] and result["rows"][0]["resolution"] == "link"
    assert len(result["rows"][0]["matches"]) == 1
    for invalid in ([], [True], [1, 1], [2]):
        with pytest.raises(ledger.ImportFailure):
            ledger.commit(req, other | {"token": result["token"], "links": invalid})
    receipt, status = ledger.commit(req, other | {"token": result["token"], "links": [1]})
    assert status == 201
    active, = ledger.history(req, {"shop": "US-01"})["items"]
    linked, = ledger.history(req, {"shop": "US-01", "batch_id": str(receipt["batch_id"])})["items"]
    assert linked["linked_id"] == active["id"] and linked["status"] == "linked"
    assert ledger.commit(req, confirmation(req, other))[1] == 200


def test_585_conflicting_rates_and_invalid_rows_block_all(manager):
    from imports import ledger
    from imports.models import Batch
    req = request(signed_in())
    first, = json.loads(sample_file("rates", "json"))
    for rows in ([first, dict(first, record_id="fx2", rate="8")],
                 [first, dict(first, rate="8")], [first, dict(first, rate="NaN")]):
        data = package("rates", rows=rows)
        result = ledger.propose(req, data)
        assert result["blocked"]
        with pytest.raises(ledger.ImportFailure):
            ledger.commit(req, data | {"token": result["token"], "reason": "更正"})
    assert not Batch.objects.exists()
    ledger.commit(req, confirmation(req, package("rates")))
    altered = package("rates", rows=[dict(first, rate="8")])
    assert ledger.propose(req, altered)["blocked"]


def test_585_588_store_only_mapped_raw_values_and_keep_missing(manager):
    from imports import ledger
    from imports.models import Entry
    req = request(signed_in())
    rate, = json.loads(sample_file("rates", "json"))
    rate["original"] = rate.pop("rate")
    data = package("rates", rows=[dict(rate, rate_source="", ignored="private-internal")],
                   mapping={"original": "rate", "ignored": None})
    ledger.commit(req, confirmation(req, data))
    entry = Entry.objects.get()
    assert "ignored" not in entry.raw and "private-internal" not in str(entry.values)
    assert entry.raw["original"] == "7" and entry.values["rate"] == "7"
    assert entry.values["rate_source"] is None and entry.status == "incomplete"
    for key, value in (("date", "2026-02-30"), ("version", "-1"), ("period", "2026-13"),
                       ("batch_id", "no"), ("status", "ignored"), ("source", "\x00")):
        with pytest.raises(ledger.ImportFailure) as exc:
            ledger.history(req, {"shop": "US-01", key: value})
        assert exc.value.status == 400


def test_585_manual_evidence_changed_without_new_dataset_version(manager):
    from imports import ledger
    from imports.models import Batch
    client = signed_in()
    req = request(client)
    assert write(client).status_code == 201
    proposed = confirmation(req, package(), links=[1])
    row_id = client.get("/api/records", {"shop": "US-01"}).json()["items"][0]["id"]
    assert write(client, f"/{row_id}/revise", refund="80").status_code == 201
    with pytest.raises(ledger.ImportFailure) as exc:
        ledger.commit(req, proposed)
    assert exc.value.status == 409 and not Batch.objects.exists()


def test_585_588_reject_builtin_actor_and_preserve_actual_operator(manager):
    from imports import ledger
    from imports.models import ImportEvent
    assert manager.get("/api/demo/identities").status_code == 200
    assert post(manager, "/api/demo/identity", username="demo-operator").status_code == 200
    with pytest.raises(ledger.ImportFailure) as exc:
        ledger.propose(request(manager), package())
    assert exc.value.status == 403
    assert post(manager, "/api/demo/identity", username="finance").status_code == 200
    req = request(manager)
    rows = json.loads(sample_file("orders", "json"))
    rows[1]["shop"] = "US-02"
    with pytest.raises(ledger.ImportFailure) as exc:
        ledger.propose(req, package(rows=rows))
    assert exc.value.status == 403
    assert ledger.commit(req, confirmation(req, package()))[1] == 201
    event = ImportEvent.objects.get()
    assert event.actor == event.batch.actor == "admin"
    assert event.member.account.user.username == "finance"


def test_585_589_correction_cannot_hide_conflicting_rate_at_another_date(manager):
    from imports import ledger
    req = request(signed_in())
    first, = json.loads(sample_file("rates", "json"))
    other = dict(first, record_id="FX2", rate_date="2026-11-11", rate="8")
    ledger.commit(req, confirmation(req, package("rates", rows=[first, other])))
    moved = package("rates", rows=[dict(first, rate_date=other["rate_date"])])
    assert ledger.propose(req, moved)["blocked"]
