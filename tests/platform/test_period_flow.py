"""FR-097 从真实导入版本生成不可变账期快照。"""
from concurrent.futures import ThreadPoolExecutor
from base64 import b64decode, b64encode
import json
from datetime import timedelta
import tempfile
from threading import Barrier

from django.db import connections
from django.utils import timezone
import pytest

from backup import archive
from test_records import manager, post, signed_in, write, writer
from verify_import_stack import source

pytestmark = pytest.mark.django_db
SCOPE = dict(shop="US-01", period="2026-11")
ROOT = "/api/periods"


def confirm(client, kind, *, changed=False):
    data = source(kind, "json", changed=changed)
    preview = post(client, "/api/imports/preview", **data).json()
    return dict(data, token=preview["token"], reason="合成凭证" if changed else "",
                links=[r["line"] for r in preview["rows"] if r["resolution"] == "link"])


def seed(client):
    assert write(client).status_code == 201
    for kind in ("orders", "fees", "rates", "expected", "actual"):
        assert post(client, "/api/imports/confirm", **confirm(client, kind)).status_code == 201


def inputs(client):
    reply = client.get(ROOT, SCOPE)
    assert reply.status_code == 200, reply.content
    return {k: reply.json()[k] for k in ("shop", "period", "currency", "timezone", "version", "cutoff")}


def detail(client, pk):
    response = client.get(f"{ROOT}/{pk}", {"shop": "US-01"})
    assert response.status_code == 200, response.content
    return response.json()


def test_594_595_whole_period_is_reproducible(writer):
    seed(writer)
    plan = inputs(writer)
    assert plan["version"] == 5
    reply = post(writer, ROOT, **plan)
    assert reply.status_code == 201, reply.content
    saved = reply.json()
    assert len(saved["rows"]) == 19 and saved["rule_version"]
    total, = saved["profit"]["groups"]
    assert (total["net_sales"], total["contribution_profit"], total["contribution_rate"]) == (
        "1050.00", "380.00", "36.19%")
    assert not total["partial"] and total["computed"] == 2
    assert [o["contribution_profit"] for o in saved["profit"]["orders"]] == ["300.00", "80.00"]
    settlement = saved["settlement"]
    assert len(settlement["matched"]) == 4 and settlement["expanded"] == ["O1"] and not settlement["unmatched"]
    delta, = settlement["differences"]
    assert (delta["settlement_record_id"], delta["difference"], delta["pending_review"]) == ("S3", "10.00", True)
    assert post(writer, "/api/imports/confirm", **confirm(writer, "actual", changed=True)).status_code == 201
    assert post(writer, ROOT, **plan).json() == saved == detail(signed_in("reader"), saved["id"])
    second = post(writer, ROOT, **inputs(writer)).json()
    assert second["id"] != saved["id"] and second["version"] == 6
    assert not second["settlement"]["differences"]
    assert second["profit"] == saved["profit"]


def test_scope_time_and_version_authority(writer, manager):
    assert inputs(writer)["version"] == 0
    assert post(writer, ROOT, **inputs(writer)).status_code in (400, 409)
    seed(writer)
    plan = inputs(writer)
    for extra in (dict(actor="finance"), dict(version=6), dict(version=True), dict(timezone="UTC"),
                  dict(currency="EUR"), dict(period="2026-13"), dict(cutoff="2026-11-29T00:00:00"),
                  dict(cutoff="2001-01-01T00:00:00Z"),
                  dict(cutoff=(timezone.now() + timedelta(days=1)).isoformat())):
        assert post(writer, ROOT, **(plan | extra)).status_code in (400, 403, 409)
    assert writer.get(ROOT, SCOPE).json()["snapshots"] == []
    for actor in (signed_in("reader"), signed_in("other"), manager):
        assert post(actor, ROOT, **plan).status_code == 403
    pk = post(writer, ROOT, **plan).json()["id"]
    assert signed_in("other").get(f"{ROOT}/{pk}", {"shop": "US-01"}).status_code == 403
    assert writer.get(f"{ROOT}/{pk}", {"shop": "US-02"}).status_code == 403


def test_cutoff_timezone_must_be_valid_and_equivalent_instants_reuse_snapshot(writer):
    from datetime import datetime, timezone as tz
    seed(writer)
    data = inputs(writer)
    stamp = datetime.fromisoformat(data["cutoff"])
    same = stamp.astimezone(tz(timedelta(hours=8)))
    bad_minute = (stamp.astimezone(tz.utc) + timedelta(hours=1)).replace(tzinfo=None).isoformat() + "+00:60"
    for raw in (bad_minute, stamp.isoformat("@"), stamp.isoformat(timespec="microseconds")[:-6] + "1Z"):
        assert post(writer, ROOT, **dict(data, cutoff=raw)).status_code == 400
    result = post(writer, ROOT, **data)
    assert result.status_code == 201
    assert post(writer, ROOT, **dict(data, cutoff=same.isoformat())).json() == result.json()


def test_new_version_removing_a_row_from_the_period_does_not_resurrect_it(writer):
    seed(writer)
    before = post(writer, ROOT, **inputs(writer)).json()
    moved = source("actual", "json")
    item = json.loads(b64decode(moved["content"]))[2]
    item.update(period="2026-12", settlement_period="2026-12")
    moved.update(period="2026-12", content=b64encode(json.dumps([item]).encode()).decode())
    token = post(writer, "/api/imports/preview", **moved).json()["token"]
    assert post(writer, "/api/imports/confirm", **moved, reason="核实归属期", token=token).status_code == 201
    current = inputs(writer)
    assert current["version"] == 6
    updated = post(writer, ROOT, **current).json()
    assert len(updated["rows"]) == 18 and all(row["record_id"] != "S3" for row in updated["rows"])
    assert updated["settlement"]["unmatched"]
    assert before == detail(writer, before["id"])


@pytest.mark.django_db(transaction=True)
def test_parallel_snapshot_and_adjustment_do_not_mix_inputs(writer):
    seed(writer)
    clients = [signed_in() for _ in range(3)]
    plan = inputs(writer)
    change = confirm(clients[-1], "actual", changed=True)
    barrier = Barrier(3)

    def run(i):
        try:
            barrier.wait(timeout=10)
            if i == 2:
                return post(clients[i], "/api/imports/confirm", **change)
            return post(clients[i], ROOT, **plan)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=3) as pool:
        first, second, changed = pool.map(run, range(3))
    assert sorted([first.status_code, second.status_code]) == [200, 201] and changed.status_code == 201
    assert first.json() == second.json()
    assert first.json()["settlement"]["differences"][0]["difference"] == "10.00"
    assert inputs(writer)["version"] == 6


def test_period_backup_and_compute_rollback(writer, settings, monkeypatch):
    from periods import profit
    seed(writer)
    plan = inputs(writer)
    with monkeypatch.context() as patch:
        def fail(*a, **kw):
            raise ValueError("private row")
        patch.setattr(profit, "calculate", fail)
        response = post(writer, ROOT, **plan)
        assert response.status_code == 400 and b"private row" not in response.content
        assert not writer.get(ROOT, SCOPE).json()["snapshots"]
    saved = post(writer, ROOT, **plan).json()
    settings.SECRET_KEY = "local-synthetic-period-credential"
    with tempfile.TemporaryDirectory() as directory:
        settings.PLATFORM_BACKUP_DIR = directory
        bid = archive.create("manual")["id"]
        info = archive.inspect(bid)
        assert info["counts"]["snapshots"] == 1
        archive.restore(bid, info["digest"])
        assert detail(signed_in(), saved["id"]) == saved
