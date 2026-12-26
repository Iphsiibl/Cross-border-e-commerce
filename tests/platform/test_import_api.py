"""FR-095 HTTP 契约。使用真实会话与授权，批次事务由账本用例单独核对。"""
import base64
import csv
import io
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.db import DatabaseError, connections
from django.test import Client

import imports
from accounts.models import WorkspaceMembership
from imports.files import FIELDS, read_rows
from imports.samples import sample_file, template_csv
from platform_scenarios import BUSINESS_TEMPLATE, admin_client, create_workspace, login

pytestmark = pytest.mark.django_db
API = "/api/imports"
SHOP = {"shop": "US-01"}
PASSWORD = "Cloud-Yellow-703"
DATA = dict(SHOP, kind="actual", source="合成样例 A", period="2026-11", fmt="csv",
            filename="settlements.csv", sheet=None, mapping={}, units={},
            content=base64.b64encode(sample_file("actual", "csv")).decode())
CONFIRM = dict(DATA, token="preview-token", links=[2], reason="核对来源")


class Failure(Exception):
    def __init__(self, code, detail, status):
        self.code, self.detail, self.status = code, detail, status


@pytest.fixture
def ledger(monkeypatch):
    fake = SimpleNamespace(ImportFailure=Failure, history=Mock(), propose=Mock(), commit=Mock())
    monkeypatch.setattr(imports, "ledger", fake, raising=False)
    return fake


def post(client, path, data):
    return client.post(path, data, content_type="application/json")


@pytest.fixture
def manager(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    admin = admin_client()
    assert create_workspace(admin, **BUSINESS_TEMPLATE).status_code == 201
    return admin


def member(manager, role="finance", business=False):
    name = "biz" if business else role
    account = dict(username=name, role=role, password=PASSWORD,
                   workspace_code="OPS-01" if business else "DEMO",
                   shop_codes=["US-02" if business else "US-01"])
    assert post(manager, "/api/accounts", account).status_code == 201
    client = Client()
    assert login(client, name, PASSWORD).status_code == 200
    return client


@pytest.fixture
def finance(manager):
    return member(manager)


def denied(response):
    assert response.status_code == 403, response.content
    assert set(response.json()) == {"code", "detail"}


def test_585_download_static_sources_and_reject_business_sample(finance, manager):
    for kind in FIELDS:
        response = finance.get(API + "/template", dict(SHOP, kind=kind))
        assert response.content == template_csv(kind)
        assert "attachment" in response["Content-Disposition"]
        assert response["Cache-Control"] == "no-store"
    for fmt in ("csv", "xlsx", "json"):
        response = finance.get(API + "/sample", dict(SHOP, kind="actual", fmt=fmt))
        assert response.status_code == 200
        rows = read_rows(response.content, fmt, sheet="actual" if fmt == "xlsx" else None)
        assert rows[2].values["amount"] == "90"
        assert response["Content-Disposition"].endswith(f'actual.{fmt}"')
    biz = member(manager, business=True)
    denied(biz.get(API + "/sample", dict(shop="US-02", kind="orders", fmt="csv")))
    for path, extra in [("template", {"kind": "../orders"}), ("sample", {"kind": "actual", "fmt": "exe"})]:
        assert finance.get(API + "/" + path, {**SHOP, **extra}).status_code == 400


def test_585_587_preview_does_not_commit_and_confirmation_rechecks_scope(finance, ledger):
    ledger.propose.return_value = {"token": CONFIRM["token"], "blocked": False}
    response = post(finance, API + "/preview", DATA)
    assert response.status_code == 200 and response.json() == ledger.propose.return_value
    request, supplied = ledger.propose.call_args.args
    assert request.platform_scope.identity.username == "finance" and supplied == DATA
    ledger.commit.assert_not_called()
    result = {"batch_id": 1, "count": 4, "version": 1, "duplicates": 0}
    for status in (201, 200):
        ledger.commit.return_value = result, status
        response = post(finance, API + "/confirm", CONFIRM)
        assert response.status_code == status and response.json() == result
        assert ledger.commit.call_args.args[1] == CONFIRM
    WorkspaceMembership.objects.get(account__user__username="finance").shops.clear()
    denied(post(finance, API + "/confirm", CONFIRM))
    assert ledger.commit.call_count == 2


def test_588_get_only_viewer_and_no_unscoped_access(manager, finance, ledger):
    viewer = member(manager, "viewer")
    ledger.history.return_value = {"items": [], "version": 0, "batches": []}
    response = viewer.get(API, SHOP)
    assert response.json() == dict(ledger.history.return_value, fields=FIELDS)
    assert Client().get(API, SHOP).status_code == 401
    denied(manager.get(API, SHOP))
    denied(finance.get(API, dict(SHOP, workspace_code="OPS-01")))
    denied(finance.get(API + "?shop=US-01&shop=US-02"))
    for client, shop in ((viewer, "US-01"), (finance, "US-02")):
        for path, extra in [("export", {}), ("template", {"kind": "orders"}),
                            ("sample", {"kind": "orders", "fmt": "csv"})]:
            denied(client.get(API + "/" + path, dict(shop=shop, **extra)))
        for path, body in [("preview", DATA), ("confirm", CONFIRM)]:
            denied(post(client, API + "/" + path, dict(body, shop=shop)))
    assert manager.get("/api/demo/identities").status_code == 200
    assert post(manager, "/api/demo/identity", {"username": "demo-operator"}).status_code == 200
    denied(manager.get(API, SHOP))
    denied(post(manager, API + "/preview", DATA))
    ledger.history.assert_called_once()
    ledger.propose.assert_not_called()
    ledger.commit.assert_not_called()


def test_588_589_export_same_filters_version_and_formula_safety(finance, ledger):
    filters = dict(SHOP, version="2", kind="actual", period="2026-11", batch_id="10", sku="A-01",
                   source="合成样例 A", date="2026-11-10", order_no="O1", status="已采用")
    item = dict(id=13, batch_id=10, version=2, source=" =1+2", kind="actual", period="2026-11",
                record_id="S3", line=4, file_id="+1+1", template_version="1",
                observed_at="2026-11-10", actor="@abc", time="2026-11-10", status="已采用",
                reason='-1+1,"text"\n=abc', previous_id=3, manual_id=None, linked_id=7, raw={"customer": "private-data"},
                values={"shop": "US-01", "amount": "100", "detail_id": "0003", "basis": "\t=2",
                        "order_no": "＝1+2", "sign_semantics": "扣", "secret": "private-data"})
    for path in ("", "/export"):
        ledger.history.return_value = {"version": 2, "items": [item], "batches": []}
        response = finance.get(API + path, filters)
        assert response.status_code == 200, response.content
        assert ledger.history.call_args.args[1] == filters
    assert response["Content-Type"].startswith("text/csv") and response["Cache-Control"] == "no-store"
    assert "attachment" in response["Content-Disposition"]
    text = response.content.decode("utf-8-sig")
    assert "private-data" not in text
    row, = csv.DictReader(io.StringIO(text, newline=""))
    assert [row[key] for key in ("version", "record_id", "detail_id", "amount", "previous_id",
                                  "manual_id", "line", "sign_semantics")] == ["2", "S3", "0003", "100", "3", "", "4", "扣"]
    assert row["linked_id"] == "7"
    for field in ("source", "file_id", "actor", "reason", "basis", "order_no"):
        assert row[field] == "'" + (item | item["values"])[field]
    item.update(kind="expected", values={"expected_amount": "-100.00"})
    data = finance.get(API + "/export", SHOP).content.decode("utf-8-sig")
    assert next(csv.DictReader(io.StringIO(data)))["expected_amount"] == "-100.00"


def test_585_589_bad_request_and_degraded_ledger_no_false_success(finance, ledger, settings):
    for query in ("shop=US-01&version=2&version=1", "shop=US-01&role=finance"):
        assert finance.get(API + "/export?" + query).status_code == 400
    for body in [dict(DATA, role="finance"), ["bad"]]:
        assert post(finance, API + "/preview", body).status_code == 400
    assert finance.get(API + "/confirm", SHOP).status_code == 405
    ledger.commit.side_effect = Failure("stale", "请重新预览。", 409)
    response = post(finance, API + "/confirm", CONFIRM)
    assert response.status_code == 409 and response.json() == {"code": "stale", "detail": "请重新预览。"}
    ledger.commit.side_effect = DatabaseError("private-data")
    response = post(finance, API + "/confirm", CONFIRM)
    assert response.status_code == 503 and "private-data" not in response.content.decode()
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 12
    response = post(finance, API + "/preview", DATA)
    assert response.status_code == 400 and set(response.json()) == {"code", "detail"}
    ledger.propose.assert_not_called()
    ledger.history.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_588_concurrent_exports_keep_current_workspace_and_filters(manager, finance, ledger):
    business = member(manager, business=True)
    gate = Barrier(2)

    def history(request, filters):
        gate.wait(timeout=10)
        return {"items": [dict(source=request.platform_scope.workspace.code, version=filters["version"],
                               values={"shop": filters["shop"]})]}

    def download(client, shop, version):
        try:
            response = client.get(API + "/export", {"shop": shop, "version": version})
            assert response.status_code == 200
            item, = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))
            return item["source"], item["shop"], item["version"]
        finally:
            connections.close_all()

    ledger.history.side_effect = history
    with ThreadPoolExecutor(max_workers=2) as pool:
        demo = pool.submit(download, finance, "US-01", "2")
        biz = pool.submit(download, business, "US-02", "1")
        assert demo.result() == ("DEMO", "US-01", "2")
        assert biz.result() == ("OPS-01", "US-02", "1")
