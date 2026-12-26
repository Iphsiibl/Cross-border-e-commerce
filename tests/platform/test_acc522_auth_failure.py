"""ACC-522：口令无效与未登录访问一律拒绝，且不泄露口令、口令摘要与内部信息。

对应规格：specs/platform/FR-087.yaml ACC-522。
"""

from __future__ import annotations

import logging

import pytest

from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, login_payload, setup_payload

WRONG_PASSWORD = "Wrong-Local-2026"
# 受保护入口拒绝时不得出现的业务取值。
BUSINESS_VALUES = ("DEMO", "US-01", "USD", "America/Los_Angeles", "演示", "业务工作区")


@pytest.mark.django_db
def test_wrong_password_is_rejected(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    response = client.post(
        "/api/auth/login",
        data=login_payload(password=WRONG_PASSWORD),
        content_type="application/json",
    )
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "invalid_credentials"
    assert body["detail"]


@pytest.mark.django_db
def test_wrong_password_creates_no_session(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    response = client.post(
        "/api/auth/login",
        data=login_payload(password=WRONG_PASSWORD),
        content_type="application/json",
    )
    assert response.status_code == 401
    assert "platform_sessionid" not in client.cookies
    assert client.get("/api/session").status_code == 401


@pytest.mark.django_db
def test_unknown_account_is_rejected_without_session(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    response = client.post(
        "/api/auth/login",
        data=login_payload(username="no-such-account"),
        content_type="application/json",
    )
    assert response.status_code == 401
    assert "platform_sessionid" not in client.cookies


@pytest.mark.django_db
def test_anonymous_access_to_protected_entry_is_rejected(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    response = client.get("/api/session")
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "authentication_required"
    assert body["detail"]
    raw = response.content.decode("utf-8")
    for value in BUSINESS_VALUES:
        assert value not in raw


@pytest.mark.django_db
def test_wrong_password_plaintext_and_digest_absent_from_response_and_logs(client, caplog):
    from django.contrib.auth.models import User

    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    digest = User.objects.get(username=ADMIN_USERNAME).password

    with caplog.at_level(logging.DEBUG):
        response = client.post(
            "/api/auth/login",
            data=login_payload(password=WRONG_PASSWORD),
            content_type="application/json",
        )

    assert response.status_code == 401
    raw = response.content.decode("utf-8")
    assert WRONG_PASSWORD not in raw
    assert digest not in raw
    assert ADMIN_PASSWORD not in raw

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert WRONG_PASSWORD not in logged
    assert digest not in logged
    assert ADMIN_PASSWORD not in logged


@pytest.mark.django_db
def test_failed_responses_do_not_leak_internal_stack_or_config(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    response = client.post(
        "/api/auth/login",
        data=login_payload(password=WRONG_PASSWORD),
        content_type="application/json",
    )
    raw = response.content.decode("utf-8")
    for marker in ("Traceback", "django.", "/app/", "SECRET_KEY", "PLATFORM_DB_PASSWORD"):
        assert marker not in raw


@pytest.mark.django_db
def test_request_cannot_self_declare_role_workspace_or_shop(client):
    """身份只来自服务端会话；请求自报的角色、工作区与店铺一律不生效。"""
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/auth/login", data=login_payload(), content_type="application/json")

    forged = client.get(
        "/api/session?role=superadmin&workspace=BUSINESS&shop=US-99&source=外部"
    )
    assert forged.status_code == 200
    body = forged.json()
    assert body["role"] == "admin"
    assert body["role_label"] == "管理员"
    assert body["workspace"]["kind"] == "demo"
    assert body["workspace"]["code"] == "DEMO"
    assert body["shop"]["code"] == "US-01"
    assert body["source"] == "演示"


@pytest.mark.django_db
def test_login_request_cannot_self_declare_role_workspace_or_shop(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    response = client.post(
        "/api/auth/login",
        data={
            "username": ADMIN_USERNAME,
            "password": ADMIN_PASSWORD,
            "role": "superadmin",
            "workspace": "BUSINESS",
            "shop": "US-99",
        },
        content_type="application/json",
    )
    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "admin"
    assert body["workspace"]["kind"] == "demo"
    assert body["shop"]["code"] == "US-01"
