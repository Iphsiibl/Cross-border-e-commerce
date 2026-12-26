"""FR-096 任务状态与并发。内存替身只提供脱敏订单，不读取凭据或网络。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import Mock

import pytest
from django.contrib.auth import get_user
from django.db import DatabaseError, connections
from django.test import RequestFactory

from accounts.models import ErpGrant, WarehouseGrant, WorkspaceMembership
from accounts.services import session_scope
from erp_client import OrderPage, Rejected
from platform_scenarios import BUSINESS_TEMPLATE, admin_client, create_workspace
from test_records import PASSWORD, post, signed_in
from workspaces.models import Warehouse


pytestmark = pytest.mark.django_db(transaction=True)
REPLAY = dict(source="replay", shop="US-01", warehouse="REPLAY", start="2026-11-01",
              end="2026-11-30", scenario="normal", scheduled_at="")
CATEGORIES = ("normal", "refund", "cancelled", "exception", "other")


def request(client):
    req = RequestFactory().get("/api/sync")
    req.session = client.session
    req.user = get_user(req)
    req.platform_scope = session_scope(req, [])
    return req


@pytest.fixture
def admin(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    return admin_client()


def page(*, offset, limit, shop, warehouse, scenario, attempt, **kwargs):
    assert 0 < limit <= 200
    if offset == 50 and scenario == "renamed":
        raise Rejected("format")
    if offset == 50 and scenario == "rate" and not attempt:
        raise Rejected("http", 429)
    begin = 49 if offset == 50 and scenario in ("repeat", "refund") else offset
    return OrderPage(tuple(
        {"order_sn": f"private-order-{n}", "store_name": shop, "shipping_warehouse": warehouse,
         "order_time": "2026-11-10T08:00:00", "status": CATEGORIES[n % 5],
         "refund_status": "refunded" if n == 49 and offset and scenario == "refund" else ""}
        for n in range(begin, min(200, begin + limit))
    ), 201 if offset and scenario == "drift" else 200)


@pytest.fixture
def suite(admin, monkeypatch):
    from syncjobs import engine
    clock = [datetime(2026, 12, 10, tzinfo=timezone.utc)]
    read = Mock(side_effect=page)
    notify = Mock()
    monkeypatch.setattr(engine, "_now", lambda: clock[0])
    monkeypatch.setattr(engine, "_read_page", read)
    monkeypatch.setattr(engine, "publish_notification", notify)
    req = request(admin)

    def step(seconds=5):
        clock[0] += timedelta(seconds=seconds)
        return engine.run_once()

    return req, read, notify, step


def start_job(req, **changes):
    from syncjobs import engine
    data = REPLAY | changes
    return engine.create(req, data | {"token": engine.preview(req, data)["token"]})


def test_590_replay_scope_preview_and_bound_submission(suite):
    from syncjobs import engine
    from syncjobs.models import Job
    req, read, _, _ = suite
    assert engine.overview(req)["shops"] == [{"shop": "US-01", "warehouse": "REPLAY", "source": "replay"}]
    for forged in ({"shop": "other"}, {"warehouse": "WH"}, {"source": "erp"},
                   {"actor": "admin"}, {"workspace": "DEMO"}, {"start": "2027-01-01"}):
        with pytest.raises(engine.JobError):
            engine.preview(req, REPLAY | forged)
    read.assert_not_called()
    result = engine.preview(req, REPLAY)
    assert result["total"] == 200 and sum(result["coverage"].values()) == 50
    assert result["detail"] and not Job.objects.exists()
    payload = REPLAY | {"token": result["token"]}
    for change in ({"token": "forged"}, {"scenario": "refund"}, {"end": "2026-11-20"}):
        with pytest.raises(engine.JobError):
            engine.create(req, payload | change)
    created = engine.create(req, payload)
    assert engine.create(req, payload)["id"] == created["id"]
    assert Job.objects.count() == 1 and created["state"] == "queued" and read.call_count == 1


@pytest.mark.parametrize("scenario", ["normal", "repeat", "refund", "rate"])
def test_591_replay_checkpoint_coverage_and_delayed_refund(suite, scenario):
    from syncjobs import engine
    from syncjobs.models import JobEvent, SyncOrder
    req, read, notify, step = suite
    job = start_job(req, scenario=scenario)
    assert job["processed"] == job["checkpoint"] == 0
    for _ in range(7):
        if not step():
            break
        current, = engine.overview(req)["jobs"]
        assert current["processed"] == current["checkpoint"] == SyncOrder.objects.count()
    assert current["state"] == "completed" and current["processed"] == 200
    assert current["coverage"]["refund"] == (41 if scenario == "refund" else 40)
    assert sum(current["coverage"].values()) == 200
    assert current["trace_id"] == job["trace_id"] and len(job["trace_id"]) == 32
    assert "private-order" not in str(list(SyncOrder.objects.values()))
    assert JobEvent.objects.filter(job_id=job["id"], state="completed").count() == 1
    notify.assert_called_once()
    assert notify.call_args.kwargs["kind"] == "sync_completed"
    assert not step()
    if scenario == "rate":
        assert [c.kwargs["offset"] for c in read.call_args_list][1:] == [0, 50, 50, 100, 150]


def test_591_schedule_one_claim_and_inflight_pause(suite):
    from syncjobs import engine
    from syncjobs.models import SyncOrder
    req, read, _, step = suite
    created = start_job(req, scheduled_at="2026-12-10T00:01:00Z")
    assert not step(59)
    entered, release = Event(), Event()
    def block(**options):
        entered.set()
        assert release.wait(timeout=10)
        return page(**options)

    def worker():
        try:
            return step(1)
        finally:
            connections.close_all()

    read.side_effect = block
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(worker)
        assert entered.wait(timeout=10)
        try:
            assert pool.submit(worker).result(timeout=8) is False
            assert engine.control(req, created["id"], "pause")["state"] == "paused"
        finally:
            release.set()
        assert first.result(timeout=10)
    assert not SyncOrder.objects.exists() and read.call_count == 2
    read.side_effect = page
    assert engine.control(req, created["id"], "resume")["state"] == "queued"
    assert step() and SyncOrder.objects.count() == 50
    assert not step(0)
    assert engine.control(req, created["id"], "cancel")["state"] == "cancelled"
    assert not step()
    with pytest.raises(engine.JobError):
        engine.control(req, created["id"], "resume")


@pytest.mark.parametrize(("control", "code", "status"), [
    ("pause", "denied", 403), ("resume", "denied", 403), ("pause", "http", 401),
    ("resume", "scope", None), ("pause", "credentials", None),
    ("resume", "certificate", None), ("cancel", "denied", 403),
])
def test_590_592_inflight_rejection_cannot_be_resumed(suite, control, code, status):
    from syncjobs import engine
    from syncjobs.models import Job, SyncOrder
    req, read, notify, step = suite
    pk = start_job(req)["id"]
    assert step()
    entered, release = Event(), Event()

    def denied(**options):
        entered.set()
        assert release.wait(timeout=10)
        raise Rejected(code, status)

    def worker():
        try:
            return step()
        finally:
            connections.close_all()

    read.side_effect = denied
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(worker)
        assert entered.wait(timeout=10)
        try:
            engine.control(req, pk, "pause")
            if control != "pause":
                engine.control(req, pk, control)
        finally:
            release.set()
        assert result.result(timeout=10)
    item, = engine.overview(req)["jobs"]
    assert item["state"] == ("cancelled" if control == "cancel" else "failed")
    assert not {"resume", "retry"}.intersection(item["actions"])
    for action in ("retry", "resume"):
        with pytest.raises(engine.JobError):
            engine.control(req, pk, action)
    assert not step(120) and read.call_count == 3
    assert item["checkpoint"] == SyncOrder.objects.count() == 50
    assert not Job.objects.get(pk=pk).lease_id
    notify.assert_not_called()


@pytest.mark.parametrize(("scenario", "state"), [("renamed", "failed"), ("drift", "incomplete")])
def test_591_592_changed_source_stops_at_checkpoint(suite, scenario, state):
    from syncjobs import engine
    req, read, notify, step = suite
    start_job(req, scenario=scenario)
    assert step() and step()
    item, = engine.overview(req)["jobs"]
    assert item["state"] == state and item["reason"] and item["checkpoint"] == 50
    assert not step() and read.call_count == 3
    notify.assert_not_called()


def test_592_retry_budget_denial_and_interrupt_atomicity(suite):
    from syncjobs import engine
    from syncjobs.models import SyncOrder
    req, read, notify, step = suite
    job = start_job(req)
    assert step() and step() and step()
    notify.side_effect = DatabaseError("sensitive-value")
    assert step()
    current, = engine.overview(req)["jobs"]
    assert current["state"] == "failed" and current["checkpoint"] == SyncOrder.objects.count() == 150
    assert "sensitive" not in str(current)
    notify.side_effect = None
    assert engine.control(req, job["id"], "retry")["state"] == "queued"
    assert step() and SyncOrder.objects.count() == 200
    other = start_job(req)
    read.side_effect = Rejected("denied", 403)
    assert step() and not step()
    with pytest.raises(engine.JobError):
        engine.control(req, other["id"], "retry")
    read.side_effect = page
    start_job(req)
    read.side_effect = Rejected("http", 429)
    read.reset_mock()
    for _ in range(10):
        step(120)
    assert 1 < read.call_count <= 4
    assert engine.overview(req)["jobs"][0]["state"] == "failed"


def test_590_592_erp_requires_both_warehouse_grants_and_rechecks(suite, admin):
    from syncjobs import engine
    from syncjobs.models import Job, SyncOrder
    _, read, _, step = suite
    assert create_workspace(admin, **BUSINESS_TEMPLATE).status_code == 201
    assert post(admin, "/api/accounts", username="bizadmin", password=PASSWORD,
                workspace_code="OPS-01", shop_codes=["US-02"], role="admin").status_code == 201
    req = request(signed_in("bizadmin"))
    member = req.platform_scope.membership
    wh = Warehouse.objects.create(workspace=member.workspace, code="WH")
    pair = dict(membership=member, shop=member.shop, warehouse=wh)
    WarehouseGrant.objects.create(**pair)
    ErpGrant.objects.create(membership=member, shop=member.shop)
    data = REPLAY | dict(source="erp", shop="US-02", warehouse="WH")
    for payload in (data, REPLAY):
        with pytest.raises(engine.JobError) as exc:
            engine.preview(req, payload)
        assert exc.value.status == 403
    assert engine.overview(req)["shops"] == [] and not read.called
    grant = ErpGrant.objects.create(**pair)
    job = start_job(req, **data)
    assert step() and SyncOrder.objects.count() == 50
    grant.delete()
    assert step() and not step()
    assert read.call_count == 2 and SyncOrder.objects.count() == 50
    assert Job.objects.get(pk=job["id"]).state == "failed"
    assert not engine.overview(req)["jobs"]


def test_592_revision_change_and_revocation_during_fetch(suite):
    from syncjobs import engine
    from syncjobs.models import Job, SyncOrder
    req, read, _, step = suite
    member = req.platform_scope.membership
    job = start_job(req)
    assert step()
    WorkspaceMembership.objects.filter(pk=member.pk).update(revision=member.revision + 1)
    assert step() and read.call_count == 2
    assert Job.objects.get(pk=job["id"]).state == "failed"
    start_job(req)
    def revoke(**options):
        WorkspaceMembership.objects.filter(pk=member.pk).update(is_active=False)
        return page(**options)
    read.side_effect = revoke
    assert step()
    assert SyncOrder.objects.count() == 50
    with pytest.raises(engine.JobError):
        engine.overview(req)


def test_591_592_expired_worker_cannot_commit_after_recovery(suite):
    from syncjobs import engine
    from syncjobs.models import Job, SyncOrder
    req, read, notify, step = suite
    start_job(req)
    assert step()
    assert not step(0)
    original = page(**(read.call_args.kwargs | {"offset": 50}))
    # 进程领取第二页后退出；只有租约超时才能接管。
    def crash(**options):
        raise SystemExit
    read.side_effect = crash
    with pytest.raises(SystemExit):
        step()
    old = Job.objects.get()
    assert old.state == "running" and old.checkpoint == 50
    connections.close_all()
    assert not step(10)
    read.side_effect = page
    assert step(65)
    assert Job.objects.get().checkpoint == SyncOrder.objects.count() == 100
    engine._finish(old, page=original)
    engine._finish(old, error=Rejected("denied", 403))
    assert Job.objects.get().checkpoint == SyncOrder.objects.count() == 100
    assert step() and step() and not step()
    assert [c.kwargs["offset"] for c in read.call_args_list][1:] == [0, 50, 50, 100, 150]
    notify.assert_called_once()


def test_590_591_source_range_error_and_missing_order_date(suite):
    from syncjobs import engine
    req, read, notify, step = suite
    one = {"order_sn": "private", "store_name": "US-01", "shipping_warehouse": "REPLAY",
           "order_time": "2026-11-10", "status": "normal"}
    for change in ({"store_name": "other"}, {"shipping_warehouse": "other"}, {"order_time": "2027-01-01"}):
        read.side_effect = lambda **kwargs: OrderPage((one | change,), 1)
        with pytest.raises(engine.JobError) as exc:
            engine.preview(req, REPLAY)
        assert exc.value.status == 403
    read.side_effect = lambda **kwargs: OrderPage((one | {"order_time": None},), 1)
    result = engine.preview(req, REPLAY)
    assert "日期" in result["detail"] and "缺" in result["detail"]
    engine.create(req, REPLAY | {"token": result["token"]})
    assert step()
    assert engine.overview(req)["jobs"][0]["state"] == "incomplete"
    notify.assert_not_called()


def test_592_changed_dataset_after_first_page_blocks_resume(suite):
    from imports.models import Batch
    from syncjobs import engine
    from syncjobs.models import Job
    req, read, _, step = suite
    job = start_job(req)
    assert step()
    assert engine.control(req, job["id"], "pause")["state"] == "paused"
    Batch.objects.create(shop=Job.objects.get().shop, source="合成样例 A", kind="orders",
                         period="2026-11", version=1, file_id="1"*64, template_version="A",
                         site="US", timezone="America/Los_Angeles", observed_at=engine._now(),
                         actor="finance", count=1)
    with pytest.raises(engine.JobError) as exc:
        engine.control(req, job["id"], "resume")
    assert exc.value.status == 409
    assert read.call_count == 2 and Job.objects.get().checkpoint == 50
