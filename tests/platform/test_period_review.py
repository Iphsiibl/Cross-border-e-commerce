"""ACC-596 / 597。真实账期快照和成员锁，仅替换独立的费用试算函数。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
from django.db import DatabaseError, connections

from imports import ledger
from periods.review import services
from periods.review.models import ReviewEvent
from test_import_ledger import confirmation, package, request
from test_period_flow import ROOT, confirm, detail, inputs, seed
from test_records import manager, post, signed_in, writer

pytestmark = pytest.mark.django_db(transaction=True)
SHOP = "US-01"


@pytest.fixture
def initial(writer, monkeypatch):
    monkeypatch.setattr(services, "_analysis", lambda snapshot, changes: {"changes": changes})
    seed(writer)
    return post(writer, ROOT, **inputs(writer)).json()


def corrected(client):
    payload = confirm(client, "actual", changed=True)
    assert post(client, "/api/imports/confirm", **payload).status_code == 201
    return post(client, ROOT, **inputs(client)).json()


def edit(req, snapshot, revision, action, **kwargs):
    return services.change(req, snapshot["id"], dict(shop=SHOP, revision=revision, action=action, **kwargs))


def lock(req, snapshot, revision=0, previous=None):
    return edit(req, snapshot, revision, "lock", confirm=True, previous_id=previous)


def race(fn):
    requests = [request(signed_in(name)) for name in ("finance", "peer")]
    barrier = Barrier(2)

    def worker(req):
        try:
            barrier.wait(timeout=10)
            return fn(req)["revision"]
        except ledger.ImportFailure as exc:
            return exc.status
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        return sorted(pool.map(worker, requests))


def test_596_review_and_close_are_bound_to_locked_successor(initial, writer):
    req = request(writer)
    ref = initial["settlement"]["differences"][0]["refs"][1]
    state = services.overview(req, SHOP, initial["id"])
    assert not state["locked"] and state["revision"] == 0 and state["items"][0]["state"] == "open"
    with pytest.raises(ledger.ImportFailure):
        edit(req, initial, 0, "close", ref=ref, correction_id=initial["id"], reason="自称核平")
    item, = edit(req, initial, 0, "claim", ref=ref)["items"]
    assert item["owner"] == "finance" and item["state"] == "claimed"
    assert lock(req, initial, 1)["locked"]
    successor = corrected(writer)
    target = dict(ref=ref, correction_id=successor["id"], reason="已核对原始账单与更正凭证")
    for text in (None, "", " ", "凭证\x00", "凭证\x01", "😀" * 16384, "=" + "a" * 32766):
        with pytest.raises(ledger.ImportFailure):
            edit(req, initial, 2, "evidence", ref=ref, reason=text)
    with pytest.raises(ledger.ImportFailure):
        edit(req, initial, 2, "review", **target)
    evidence = edit(req, initial, 2, "evidence", ref=ref, reason="凭证 S3")
    assert evidence["items"][0]["state"] == "documented"
    with pytest.raises(ledger.ImportFailure):
        edit(req, initial, 3, "review", **target)
    with pytest.raises(ledger.ImportFailure):
        lock(req, successor)
    assert services.overview(req, SHOP, successor["id"])["previous_id"] == initial["id"]
    assert lock(req, successor, previous=initial["id"])["previous_id"] == initial["id"]
    for bad in ({"correction_id": initial["id"]}, {"correction_id": True}, {"reason": "  "}):
        with pytest.raises(ledger.ImportFailure):
            edit(req, initial, 3, "review", **(target | bad))
    assert race(lambda actor: edit(actor, initial, 3, "review", **target)) == [4, 409]
    third = post(writer, ROOT, **inputs(writer)).json()
    lock(req, third, previous=successor["id"])
    assert services.overview(req, SHOP, successor["id"])["previous_id"] == initial["id"]
    with pytest.raises(ledger.ImportFailure):
        edit(req, initial, 4, "close", **dict(target, correction_id=third["id"]))
    with pytest.raises(ledger.ImportFailure):
        edit(req, initial, 4, "close", **dict(target, correction_id=initial["id"]))
    assert race(lambda actor: edit(actor, initial, 4, "close", **target)) == [5, 409]
    with pytest.raises(ledger.ImportFailure):
        edit(req, initial, 5, "evidence", ref=ref, reason="改写凭证")
    state = services.overview(req, SHOP, initial["id"], export=True)
    item, = state["items"]
    assert item["state"] == "closed" and item["correction_id"] == successor["id"]
    assert item["evidence"] == "凭证 S3" and state["locked"]
    assert [e["action"] for e in state["events"]] == ["claim", "lock", "evidence", "review", "close"]
    assert all(e["actor"] and e["time"] for e in state["events"])
    assert detail(writer, initial["id"]) == initial
    assert detail(writer, successor["id"]) == successor


def test_replacement_pair_with_same_amounts_but_new_identity_cannot_close(initial, writer):
    req = request(writer)
    ref = initial["settlement"]["differences"][0]["refs"][1]
    edit(req, initial, 0, "claim", ref=ref)
    edit(req, initial, 1, "evidence", ref=ref, reason="已取得原明细")
    lock(req, initial, 2)
    for kind, rid in [("expected", "P3"), ("actual", "S3")]:
        original = next(r["values"] for r in initial["rows"] if r["record_id"] == rid)
        row = dict(original, detail_id="另一明细")
        if kind == "actual":
            row["amount"] = "100"
        data = package(kind, rows=[row])
        ledger.commit(req, confirmation(req, data, reason="更正共同明细号"))
    other = post(writer, ROOT, **inputs(writer)).json()
    assert other["settlement"]["status"] == "已对账"
    lock(req, other, previous=initial["id"])
    with pytest.raises(ledger.ImportFailure):
        edit(req, initial, 3, "review", ref=ref, correction_id=other["id"], reason="看似同一差异")


def test_viewer_export_and_revocation(initial, writer, manager):
    viewer = request(signed_in("reader"))
    assert services.overview(viewer, SHOP, initial["id"])["revision"] == 0
    for req in (viewer, request(manager), request(signed_in("other"))):
        with pytest.raises(ledger.ImportFailure) as err:
            services.overview(req, SHOP, initial["id"], export=True)
        assert err.value.status == 403
        with pytest.raises(ledger.ImportFailure) as err:
            lock(req, initial)
        assert err.value.status == 403
    req = request(writer)
    req.platform_scope.membership.shops.clear()
    with pytest.raises(ledger.ImportFailure) as err:
        lock(req, initial)
    assert err.value.status == 403
    assert not ReviewEvent.objects.exists()


def test_597_adjustment_rollback_and_frozen_analysis(initial, writer, monkeypatch):
    req = request(writer)
    fee = next(row for row in initial["rows"] if row["record_id"] == "O2-ad_fee")
    change = dict(ref=fee["id"], amount="2.305", rule="凭证分摊 v1", reason="订单广告凭据")
    with pytest.raises(ledger.ImportFailure):
        edit(req, initial, 0, "allocate", **change)
    body = package("fees", rows=[dict(fee["values"], scope="全店")])
    ledger.commit(req, confirmation(req, body, reason="原费用覆盖全店"))
    new = post(writer, ROOT, **inputs(writer)).json()
    change["ref"] = new["profit"]["unallocated"][0]["id"]
    for bad in ({"ref": True}, {"amount": 1.0}, {"rule": " "}, {"reason": ""}, {"actor": "admin"}):
        with pytest.raises(ledger.ImportFailure):
            edit(req, new, 0, "allocate", **(change | bad))
    with monkeypatch.context() as patch:
        patch.setattr(services, "_analysis", Mock(side_effect=ValueError("非法分摊")))
        with pytest.raises(ledger.ImportFailure):
            edit(req, new, 0, "allocate", **change)
    with monkeypatch.context() as patch:
        patch.setattr(ReviewEvent.objects, "create", Mock(side_effect=DatabaseError("不可用")))
        with pytest.raises(ledger.ImportFailure) as err:
            edit(req, new, 0, "allocate", **change)
        assert err.value.status == 503
    assert not ReviewEvent.objects.exists()
    changed = edit(req, new, 0, "allocate", **change)
    assert changed["analysis"]["changes"] == [change]
    assert changed["events"][0]["rule"] == change["rule"]
    assert changed["events"][0]["amount"] == "2.305"
    assert race(lambda user: lock(user, new, 1)) == [2, 409]
    monkeypatch.setattr(services, "_analysis", Mock(side_effect=AssertionError("不得重新试算")))
    frozen = services.overview(req, SHOP, new["id"])
    assert frozen["analysis"] == changed["analysis"]
    with pytest.raises(ledger.ImportFailure):
        edit(req, new, 2, "allocate", **change)
    assert frozen == services.overview(req, SHOP, new["id"])
    assert ReviewEvent.objects.count() == 2


def test_untrusted_parameters_and_forged_claim(initial, writer):
    req = request(writer)
    expected, actual = initial["settlement"]["differences"][0]["refs"]
    for data in ({"confirm": 1}, {"previous_id": True}, {"previous_id": initial["id"]},
                 {"revision": False}, {"revision": -1}, {"actor": "fake"}, {"action": []}):
        with pytest.raises(ledger.ImportFailure):
            services.change(req, initial["id"], dict(shop=SHOP, action="lock", revision=0,
                                                     confirm=True, previous_id=None) | data)
    for ref in (expected, actual + 500, True, "1"):
        with pytest.raises(ledger.ImportFailure):
            edit(req, initial, 0, "claim", ref=ref)
    assert not ReviewEvent.objects.exists()
