"""ACC-599 在真实账期和授权上下文中验证离线规则及并发回放限额。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
from django.db import connections

from test_import_ledger import request
from test_period_flow import ROOT, inputs, seed
from test_records import manager, post, signed_in, writer

pytestmark = pytest.mark.django_db(transaction=True)


def test_budget_protects_parallel_investigations_and_never_decides_cause(
        manager, writer, settings, tmp_path, monkeypatch):
    from periods.investigation import investigate

    monkeypatch.setenv("PLATFORM_TRACE_DIR", str(tmp_path))
    seed(writer)
    item = post(writer, ROOT, **inputs(writer)).json()
    ref = item["settlement"]["differences"][0]["refs"][1]
    pk = item["id"]
    args = ("US-01", pk, ref)
    fake = Mock(return_value={"cause": "无凭证的断言", "action": "close"})
    settings.PLATFORM_MODEL_ENABLED = False
    expected = investigate(request(writer), *args, replay=fake)
    fake.assert_not_called()
    assert expected["mode"] == "rules" and expected["missing"] and expected["checklist"]
    assert {tool["tool"] for tool in expected["evidence"]} == {"orders", "rates", "settlements"}
    settings.PLATFORM_MODEL_ENABLED = True
    settings.PLATFORM_MODEL_LIMIT = 1
    clients = [request(signed_in(name)) for name in ("finance", "peer")]
    gate = Barrier(len(clients))

    def run(req):
        try:
            gate.wait(timeout=15)
            return investigate(req, *args, replay=fake)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=len(clients)) as pool:
        assert list(pool.map(run, clients)) == [expected, expected]
    fake.assert_called_once()
    assert fake.call_args.args == (dict(category="refund", rate_status="missing",
                                        tools=["orders", "rates", "settlements"]),)
    report = manager.get("/api/operations/summary").json()
    assert report["model"]["used"] == report["model"]["calls"] == 1
    assert report["model"]["denied"] >= 1 and report["alerts"]
    query = {"shop": "US-01", "ref": ref}
    assert writer.get(f"{ROOT}/{pk}/investigation", query).json() == expected
    assert signed_in("reader").get(f"{ROOT}/{pk}/investigation", query).status_code == 403
    assert writer.get(f"{ROOT}/{pk}/review", {"shop": "US-01"}).json()["revision"] == 0
