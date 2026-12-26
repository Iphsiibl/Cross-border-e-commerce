"""ACC-590～592 使用正式会话，替换任务内核。拒绝必须发生在排队或取数之前。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.db import DatabaseError
from django.test import Client

from accounts.models import ErpGrant, WarehouseGrant, WorkspaceMembership
from platform_scenarios import BUSINESS_TEMPLATE, admin_client, create_account, create_workspace, login
from workspaces.models import Warehouse

pytestmark = pytest.mark.django_db
JOBS = "/api/sync/jobs"
PREVIEW = "/api/sync/preview"
REPLAY = dict(source="replay", shop="US-01", warehouse="REPLAY", scenario="normal",
              start="2026-11-01", end="2026-11-30", scheduled_at="")
ERP = dict(REPLAY, source="erp", shop="US-02", warehouse="W1")


def post(client, path, payload):
    return client.post(path, payload, content_type="application/json")


def denied(response):
    assert response.status_code == 403, response.content
    assert set(response.json()) == {"code", "detail"}


@pytest.fixture
def admin(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    return admin_client()


def account(admin, workspace, shop, role):
    password = "Indigo-704-Local"
    assert create_account(admin, username="other", password=password,
                          workspace_code=workspace, shop_code=shop, role=role).status_code == 201
    client = Client()
    assert login(client, "other", password).status_code == 200
    return client


@pytest.fixture
def engine(monkeypatch):
    import syncjobs

    class JobError(Exception):
        def __init__(self, code, detail, status):
            self.code, self.detail, self.status = code, detail, status

    job = {"id": 2, "status": "queued", "checkpoint": 0}
    engine = SimpleNamespace(
        JobError=JobError, overview=Mock(return_value={"items": [job]}),
        preview=Mock(return_value={"source": "replay", "total": 200, "token": "preview-proof"}),
        create=Mock(return_value=job), control=Mock(return_value=job),
    )
    monkeypatch.setattr(syncjobs, "engine", engine, raising=False)
    return engine


def test_590_592_real_session_replay_and_admin_controls(admin, engine):
    assert admin.get(JOBS).json() == engine.overview.return_value
    response = post(admin, PREVIEW, REPLAY)
    assert response.json() == engine.preview.return_value and response["Cache-Control"] == "no-store"
    request, data = engine.preview.call_args.args
    assert request.platform_scope.membership.initial_admin and data == REPLAY
    for scheduled in ("", "2030-11-22T12:00:00+08:00"):
        body = dict(REPLAY, scheduled_at=scheduled, token="preview-proof")
        result = post(admin, JOBS, body)
        assert result.status_code == 201 and result.json() == engine.create.return_value
        assert engine.create.call_args.args[1] == body
    for action in ("pause", "resume", "cancel", "retry"):
        assert post(admin, f"{JOBS}/2/{action}", {}).status_code == 200
        assert engine.control.call_args.args[1:] == (2, action)
    assert admin.get(JOBS + "/2/resume").status_code == 405


def test_590_no_spoofed_or_cross_workspace_requests(admin, engine):
    assert Client().get(JOBS).status_code == 401
    denied(admin.get(JOBS, HTTP_X_WORKSPACE_CODE="OPS-01"))
    denied(post(admin, PREVIEW, dict(REPLAY, workspace_code="OPS-01")))
    for change in ({"warehouse": "W1"}, {"shop": "US-02"}, {"source": "erp"},
                   {"role": "admin"}, {"actor": "other"}, {"username": "other"}):
        denied(post(admin, PREVIEW, REPLAY | change))
        denied(post(admin, JOBS, dict(REPLAY | change, token="x")))
    viewer = account(admin, "DEMO", "US-01", "viewer")
    denied(viewer.get(JOBS))
    denied(post(viewer, PREVIEW, REPLAY))
    denied(post(viewer, JOBS + "/2/resume", {}))
    assert admin.get("/api/demo/identities").status_code == 200
    assert post(admin, "/api/demo/identity", {"username": "demo-operator"}).status_code == 200
    denied(admin.get(JOBS))
    denied(post(admin, PREVIEW, REPLAY))
    for operation in (engine.overview, engine.preview, engine.create, engine.control):
        operation.assert_not_called()


def test_590_erp_requires_both_grants_and_rechecks_on_create(admin, engine):
    assert create_workspace(admin, **BUSINESS_TEMPLATE).status_code == 201
    client = account(admin, "OPS-01", "US-02", "admin")
    member = WorkspaceMembership.objects.get(account__user__username="other")
    warehouse = Warehouse.objects.create(workspace=member.workspace, code="W1")
    scope = dict(membership=member, shop=member.shop)
    WarehouseGrant.objects.create(**scope, warehouse=warehouse)
    ErpGrant.objects.create(**scope, warehouse=None)
    denied(post(client, PREVIEW, ERP))
    denied(post(client, PREVIEW, REPLAY))
    engine.preview.assert_not_called()
    grant = ErpGrant.objects.create(**scope, warehouse=warehouse)
    assert post(client, PREVIEW, ERP).status_code == 200
    assert engine.preview.call_count == 1
    grant.delete()
    denied(post(client, JOBS, dict(ERP, token="preview-proof")))
    engine.create.assert_not_called()


def test_590_591_inputs_bounded_before_dispatch(admin, engine):
    for change in ({"start": "2026-02-30"}, {"end": "2026-10-02"}, {"end": "20261130"},
                   {"scenario": "other"}, {"shop": ["US-01"]}, {"scheduled_at": "not-a-date"},
                   {"source": "external"}, {"offset": 0}, {"url": "arbitrary"}, {"token": "x"}):
        result = post(admin, PREVIEW, REPLAY | change)
        assert result.status_code == 400, result.content
    assert post(admin, PREVIEW + "?shop=US-01", REPLAY).status_code == 400
    assert admin.get(JOBS + "?source=erp").status_code == 400
    assert post(admin, JOBS, REPLAY).status_code == 400
    assert post(admin, JOBS + "/2/cancel", {"extra": 1}).status_code == 400
    assert post(admin, JOBS + "/2/other", {}).status_code == 400
    duplicate = '{"shop":"other","shop":"US-01"}'
    assert post(admin, PREVIEW, duplicate).status_code == 400
    for operation in (engine.overview, engine.preview, engine.create, engine.control):
        operation.assert_not_called()


def test_592_conflict_and_storage_failure_sanitized(admin, engine):
    engine.create.side_effect = engine.JobError("stale", "请重新预览。", 409)
    response = post(admin, JOBS, dict(REPLAY, token="old"))
    assert response.status_code == 409
    assert response.json() == {"code": "stale", "detail": "请重新预览。"}
    engine.control.side_effect = DatabaseError("private")
    response = post(admin, JOBS + "/2/pause", {})
    assert response.status_code == 503 and "private" not in response.content.decode()
