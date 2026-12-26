"""ACC-520：一键启动后首次创建本地管理员，用同一账号与口令登录进入演示工作区。

对应规格：specs/platform/FR-087.yaml ACC-520。
"""

from __future__ import annotations

import pytest

from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, login_payload, setup_payload

pytestmark = pytest.mark.django_db


def test_setup_creates_admin_and_returns_identity(client):
    response = client.post("/api/setup", data=setup_payload(), content_type="application/json")
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["username"] == ADMIN_USERNAME
    assert body["role"] == "admin"
    assert body["role_label"] == "管理员"
    assert body["workspace"]["kind"] == "demo"
    assert body["workspace"]["kind_label"] == "演示"
    assert body["shop"]["code"] == "US-01"
    assert body["source"] == "演示"


def test_setup_does_not_create_a_session(client):
    """首次创建只返回身份，登录是独立一步。"""
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    response = client.get("/api/session")
    assert response.status_code == 401


def test_login_with_same_credentials_enters_demo_workspace(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    response = client.post(
        "/api/auth/login", data=login_payload(), content_type="application/json"
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["username"] == ADMIN_USERNAME
    assert body["role_label"] == "管理员"
    assert body["workspace"]["kind_label"] == "演示"
    assert body["shop"]["code"] == "US-01"
    assert body["source"] == "演示"


def test_session_endpoint_reports_identity_workspace_shop_and_source(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/auth/login", data=login_payload(), content_type="application/json")
    response = client.get("/api/session")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["role_label"] == "管理员"
    assert body["workspace"]["kind_label"] == "演示"
    assert body["shop"]["code"] == "US-01"
    assert body["source"] == "演示"


def test_login_with_same_password_still_succeeds_afterwards(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    for _ in range(3):
        response = client.post(
            "/api/auth/login", data=login_payload(), content_type="application/json"
        )
        assert response.status_code == 200, response.content


def test_workspace_and_shop_use_explicit_local_configuration(client):
    from workspaces.models import Shop, Workspace

    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    workspace = Workspace.objects.get(code="DEMO")
    shop = Shop.objects.get(workspace=workspace)
    assert workspace.kind == "demo"
    assert shop.code == "US-01"
    assert shop.site == "US"
    assert shop.timezone == "America/Los_Angeles"
    assert shop.currency == "USD"


def test_password_is_stored_as_digest_only(client):
    from django.contrib.auth.models import User

    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    user = User.objects.get(username=ADMIN_USERNAME)
    assert user.password != ADMIN_PASSWORD
    assert ADMIN_PASSWORD not in user.password
    assert user.password.startswith("pbkdf2_")
    assert user.check_password(ADMIN_PASSWORD)
