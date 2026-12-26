"""ACC-533：未登录、已退出与口令错误三类身份一律被拒。

对应 FR-088 的 ACC-533：工作区隔离不放宽 FR-087 的会话边界，ACC-522 与 ACC-523
的结论保持不变；被拒绝的请求不建立会话也不产生业务写入。
"""

from __future__ import annotations

import pytest
from django.contrib.sessions.models import Session
from django.test import Client

from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, login_payload, setup_payload
from platform_scenarios import BUSINESS_WORKSPACE_CODE, DEMO_WORKSPACE_CODE, login, two_workspaces

PROTECTED_PATHS = (
    "/api/shops",
    "/api/shops/US-01",
    "/api/warehouses",
    "/api/accounts",
    "/api/summary",
    "/api/workspaces",
    "/api/session",
)


@pytest.mark.django_db
def test_anonymous_identity_is_denied_on_every_workspace_resource():
    """未登录访问任一工作区的资源一律被拒。"""
    client = Client()
    sessions_before = Session.objects.count()

    for path in PROTECTED_PATHS:
        response = client.get(path)
        assert response.status_code == 401, (path, response.content)
        body = response.json()
        assert set(body) == {"code", "detail"}
        for key in ("items", "total", "shops", "accounts"):
            assert key not in body, (path, key)

    assert Session.objects.count() == sessions_before


@pytest.mark.django_db
def test_logged_out_identity_is_denied(two_workspaces):
    """退出后旧会话访问受保护入口被拒绝。"""
    client = Client()
    assert login(client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200
    assert client.post("/api/auth/logout", content_type="application/json").status_code == 200

    for path in PROTECTED_PATHS:
        response = client.get(path)
        assert response.status_code == 401, (path, response.content)
        body = response.json()
        assert set(body) == {"code", "detail"}
        assert "items" not in body and "total" not in body


@pytest.mark.django_db
def test_wrong_password_identity_is_denied_and_creates_no_session():
    """口令错误不建立会话，随后的受保护访问仍被拒绝。"""
    client = Client()
    sessions_before = Session.objects.count()

    denied = client.post(
        "/api/auth/login",
        login_payload(password="Wrong-Synthetic-2026"),
        content_type="application/json",
    )
    assert denied.status_code == 401, denied.content
    assert Session.objects.count() == sessions_before

    for path in PROTECTED_PATHS:
        response = client.get(path)
        assert response.status_code == 401, (path, response.content)
        body = response.json()
        assert "items" not in body and "total" not in body


@pytest.mark.django_db
def test_denied_identity_produces_no_business_write(two_workspaces):
    """被拒绝的请求不建立会话也不产生业务写入。"""
    from accounts.models import AccountProfile, WorkspaceMembership
    from workspaces.models import Shop, Workspace

    counts_before = (
        Workspace.objects.count(),
        Shop.objects.count(),
        AccountProfile.objects.count(),
        WorkspaceMembership.objects.count(),
        Session.objects.count(),
    )

    anonymous = Client()
    assert anonymous.get("/api/shops").status_code == 401
    assert anonymous.get("/api/shops", {"workspace": BUSINESS_WORKSPACE_CODE}).status_code == 401
    assert anonymous.get("/api/shops", {"workspace": DEMO_WORKSPACE_CODE}).status_code == 401

    counts_after = (
        Workspace.objects.count(),
        Shop.objects.count(),
        AccountProfile.objects.count(),
        WorkspaceMembership.objects.count(),
        Session.objects.count(),
    )
    assert counts_after == counts_before


@pytest.mark.django_db
def test_fr087_session_boundary_still_holds():
    """ACC-522 与 ACC-523 的结论保持不变。"""
    client = Client()
    assert client.post("/api/setup", setup_payload(), content_type="application/json").status_code == 201

    wrong = client.post(
        "/api/auth/login",
        login_payload(password="Wrong-Synthetic-2026"),
        content_type="application/json",
    )
    assert wrong.status_code == 401
    assert client.get("/api/session").status_code == 401

    good = client.post("/api/auth/login", login_payload(), content_type="application/json")
    assert good.status_code == 200
    assert client.get("/api/session").status_code == 200
    assert client.post("/api/auth/logout", content_type="application/json").status_code == 200
    assert client.get("/api/session").status_code == 401
    assert client.post("/api/auth/login", login_payload(), content_type="application/json").status_code == 200
    assert ADMIN_USERNAME
    assert ADMIN_PASSWORD
