"""ACC-593 仅使用合成账期、独立测试库及可追溯费用文件。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from threading import Barrier
from unittest.mock import Mock

import pytest
from django.db import DatabaseError, connections
from django.utils import timezone

from accounts.models import WorkspaceMembership
from imports import ledger
from imports.models import Batch, Entry, ImportEvent
from imports.samples import sample_file
from test_import_ledger import confirmation, package, request
from test_records import manager, post, signed_in


pytestmark = pytest.mark.django_db(transaction=True)
AREA = {"shop": "US-01", "period": "2026-11"}
RULE = dict(AREA, field="fees.amount", source="ERP费用", version=0)
SAMPLE = json.loads(sample_file("fees", "json"))[0]
ORIGINAL = package("fees", rows=[SAMPLE], source="本地手工费用")
EXAMPLE = dict(SAMPLE, amount="1450", record_id="ERP-1", basis="ERP 成本表", extra="不保存此列")


@pytest.fixture
def finance(manager, monkeypatch):
    from imports.quality import services
    monkeypatch.setattr(services, "_check", lambda rows, period: [])
    # 独立工作树没有并行开发的 ledger.review 分流，保留真实映射、权限、令牌、行号及既有数据。
    prepare = ledger._prepare

    def classified(*args, **kwargs):
        plan = prepare(*args, **kwargs)
        for row in plan.rows:
            if row["resolution"] == "link":
                row["resolution"] = "review"
                plan.blocked = True
        return plan

    monkeypatch.setattr(ledger, "_prepare", classified)
    req = request(signed_in())
    ledger.commit(req, confirmation(req, ORIGINAL))
    return req


def submit(req, **changes):
    data = package("fees", rows=[EXAMPLE | changes], source="ERP费用", mapping={"extra": None})
    preview = ledger.propose(req, data)
    return data | {"token": preview["token"], "line": 1}


def decision(case, **changes):
    return dict(AREA, id=case["id"], decision="adopt", reason="核对ERP费用单和商品行") | changes


def race(call, values):
    start = Barrier(2)
    def worker(value):
        try:
            start.wait(timeout=10)
            return call(value)
        except ledger.ImportFailure as exc:
            return exc.status
        finally:
            connections.close_all()
    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(worker, values))


def test_593_rule_history_and_concurrent_edit(finance):
    from imports.quality import services
    from imports.quality.models import SourceRule
    other = request(signed_in("peer"))
    results = race(lambda req: services.rule(req, RULE), [finance, other])
    assert results.count(None) == results.count(409) == 1
    services.rule(finance, RULE | {"version": 1, "source": "核定来源"})
    assert list(SourceRule.objects.order_by("version").values_list("source", flat=True)) == ["ERP费用", "核定来源"]
    assert services.overview(finance, AREA)["rules"] == [dict(field="fees.amount", source="核定来源", version=2)]
    for changes in ({"version": 1}, {"version": True}, {"field": "raw"}, {"source": "  "}):
        with pytest.raises(ledger.ImportFailure):
            services.rule(finance, RULE | changes)
    assert SourceRule.objects.count() == 2


def test_593_case_isolation_concurrent_adoption_and_old_snapshot(finance):
    from imports.quality import services
    services.rule(finance, RULE)
    data = submit(finance)
    services.review(finance, data)
    services.review(finance, data)
    case, = services.overview(finance, AREA)["cases"]
    assert (case["original"], case["candidate"], case["currency"]) == ("1400", "1450", "CNY")
    assert case["rule_version"] == 1 and case["state"] == "pending"
    assert Entry.objects.get().values["amount"] == "1400"
    with pytest.raises(ledger.ImportFailure):
        services.resolve(finance, decision(case, reason="  "))
    other = request(signed_in("peer"))
    results = race(lambda req: services.resolve(req, decision(case)), [finance, other])
    assert results.count(None) == results.count(409) == 1
    assert Batch.objects.count() == Entry.objects.count() == ImportEvent.objects.count() == 2
    previous, = ledger.history(finance, AREA | {"version": "1"})["items"]
    current, = ledger.history(finance, AREA)["items"]
    assert previous["values"]["amount"] == "1400" and current["values"]["amount"] == "1450"
    assert current["previous_id"] == previous["id"] and current["record_id"] == previous["record_id"]
    assert current["source"] == previous["source"] == "本地手工费用" and current["reason"]
    assert "不保存此列" not in str(current)
    approved, = services.overview(finance, AREA)["cases"]
    assert approved["state"] == "adopted" and approved["reason"] and approved["version"] == 2


def test_593_no_rule_keep_result_and_reopen_after_rule_change(finance):
    from imports.quality import services
    services.review(finance, submit(finance))
    original, = services.overview(finance, AREA)["cases"]
    assert original["rule_version"] == 0
    services.rule(finance, RULE)
    with pytest.raises(ledger.ImportFailure) as exc:
        services.resolve(finance, decision(original))
    assert exc.value.status == 409
    services.review(finance, submit(finance))
    cases = services.overview(finance, AREA)["cases"]
    assert {case["rule_version"] for case in cases} == {0, 1}
    case = next(case for case in cases if case["rule_version"] == 1)
    services.resolve(finance, decision(case, decision="keep"))
    kept = next(c for c in services.overview(finance, AREA)["cases"] if c["id"] == case["id"])
    assert kept["state"] == "kept" and kept["reason"]
    assert Entry.objects.get().values["amount"] == "1400"


def test_593_preview_identity_line_currency_and_stale_record(finance):
    from imports.quality import services
    valid = submit(finance)
    for payload in (valid | {"token": "forged"}, valid | {"line": 2}, valid | {"line": True},
                    valid | {"mapping": {}}, valid | {"source": "changed"}, submit(finance, currency="USD"),
                    submit(finance, basis=""), submit(finance, amount="NaN")):
        with pytest.raises(ledger.ImportFailure):
            services.review(finance, payload)
    assert not services.overview(finance, AREA)["cases"]
    services.review(finance, valid)
    updated = package("fees", rows=[dict(SAMPLE, amount="1490")], source="本地手工费用")
    ledger.commit(finance, confirmation(finance, updated, reason="手工更正"))
    with pytest.raises(ledger.ImportFailure):
        services.review(finance, valid)
    old = services.overview(finance, AREA)["cases"][0]
    with pytest.raises(ledger.ImportFailure) as exc:
        services.resolve(finance, decision(old))
    assert exc.value.status == 409


def test_593_failed_audit_rolls_back_case_and_entry(finance, monkeypatch):
    from imports.quality import services
    services.review(finance, submit(finance))
    case, = services.overview(finance, AREA)["cases"]
    monkeypatch.setattr(ImportEvent, "save", Mock(side_effect=DatabaseError("private")))
    with pytest.raises(ledger.ImportFailure) as exc:
        services.resolve(finance, decision(case))
    assert exc.value.status == 503 and "private" not in exc.value.detail
    data = services.overview(finance, AREA)
    assert data["version"] == 1 and data["cases"][0]["state"] == "pending"
    assert Batch.objects.count() == Entry.objects.count() == 1


def test_593_before_use_and_one_scheduled_worker(finance, monkeypatch):
    from imports.quality import services
    now = timezone.now()
    issues = [{"type": "unlinked", "kind": "fees", "field": "order_no",
               "record_id": SAMPLE["record_id"], "detail": "订单不存在"}]
    checker = Mock(return_value=issues)
    monkeypatch.setattr(services, "_check", checker)
    assert services.overview(finance, AREA)["issues"] == issues
    rows = checker.call_args.args[0]
    assert len(rows) == 1 and rows[0]["kind"] == "fees" and rows[0]["source"] == "本地手工费用"
    assert rows[0]["values"] == SAMPLE
    future = now + timedelta(days=1)
    services.schedule(finance, AREA | {"scheduled_at": future.isoformat()})
    assert not services.run_due()
    services.schedule(finance, AREA | {"scheduled_at": now.isoformat()})
    checker.reset_mock()
    assert sorted(race(lambda _: services.run_due(), (1, 2))) == [False, True]
    checker.assert_called_once()
    scans = services.overview(finance, AREA)["scans"]
    assert {s["state"] for s in scans} == {"queued", "completed"}
    assert next(s for s in scans if s["state"] == "completed")["issues"] == issues


@pytest.mark.parametrize("cause", ["revoke", "version"])
def test_593_stale_scan_does_not_read_rows(finance, cause, monkeypatch):
    from imports.quality import services
    from imports.quality.models import Scan
    services.schedule(finance, AREA | {"scheduled_at": timezone.now().isoformat()})
    if cause == "revoke":
        WorkspaceMembership.objects.filter(pk=finance.platform_scope.membership.pk).update(is_active=False)
    else:
        ledger.commit(finance, confirmation(finance, package("orders")))
    checker = Mock(return_value=[])
    monkeypatch.setattr(services, "_check", checker)
    assert services.run_due() and not services.run_due()
    checker.assert_not_called()
    assert Scan.objects.get().state == "failed" and Scan.objects.get().issues == []


def test_593_viewer_readonly_and_shop_filter(finance):
    from imports.quality import services
    reader = request(signed_in("reader"))
    assert services.overview(reader, AREA)["version"] == 1
    for method in (services.rule, services.schedule, services.review, services.resolve):
        with pytest.raises(ledger.ImportFailure) as exc:
            method(reader, RULE)
        assert exc.value.status == 403
    with pytest.raises(ledger.ImportFailure) as exc:
        services.overview(finance, AREA | {"shop": "US-02"})
    assert exc.value.status == 403


def test_593_switched_actor_is_rechecked_before_reading(finance, manager, monkeypatch):
    from imports.quality import services
    from imports.quality.models import Scan
    assert manager.get("/api/demo/identities").status_code == 200
    assert post(manager, "/api/demo/identity", username="finance").status_code == 200
    acting = request(manager)
    scheduled = AREA | {"scheduled_at": timezone.now().isoformat()}
    services.schedule(acting, scheduled)
    scan = Scan.objects.get()
    assert scan.actor.username == "admin" and scan.member_id == finance.platform_scope.membership.pk
    assert services.run_due() and Scan.objects.get().state == "completed"
    services.schedule(acting, scheduled)
    checker = Mock(return_value=[])
    monkeypatch.setattr(services, "_check", checker)
    WorkspaceMembership.objects.filter(account__user=acting.user).update(is_active=False)
    assert services.run_due() and Scan.objects.order_by("-pk").first().state == "failed"
    checker.assert_not_called()


def test_593_concurrent_review_keeps_only_one_evidence_and_no_ignored_fields(finance):
    from imports.quality import services
    from imports.quality.models import Conflict
    second = request(signed_in("peer"))
    requests = [(who, submit(who)) for who in (finance, second)]
    assert race(lambda pair: services.review(*pair), requests) == [None, None]
    case = Conflict.objects.get()
    assert "extra" not in case.raw and "不保存此列" not in str(case.values)
    assert case.values["record_id"] == "ERP-1" and case.raw["amount"] == "1450"
    assert case.file_id and case.line == 1 and case.entry.record_id == SAMPLE["record_id"]
    services.resolve(finance, decision(services.overview(finance, AREA)["cases"][0]))
    case.refresh_from_db()
    assert case.rule_id is None and case.successor.previous_id == case.entry_id
    assert case.decided_by == "finance" and case.decided_at and case.decided_version == 2
