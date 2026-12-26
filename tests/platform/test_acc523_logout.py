"""ACC-523：退出后旧会话立即失效，账号本身不受影响。

对应规格：specs/platform/FR-087.yaml ACC-523。
"""

from __future__ import annotations

import pytest
from django.test import Client

from platform_helpers import SESSION_COOKIE, login_payload, setup_payload


@pytest.mark.django_db
def test_logout_invalidates_old_session_identifier(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/auth/login", data=login_payload(), content_type="application/json")
    old_session = client.cookies[SESSION_COOKIE].value

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 200
    assert logout.json()["status"] == "logged_out"

    stale = Client()
    stale.cookies[SESSION_COOKIE] = old_session
    response = stale.get("/api/session")
    assert response.status_code == 401
    assert "请先登录" in response.json()["detail"]


@pytest.mark.django_db
def test_logout_removes_server_side_session(client):
    from django.contrib.sessions.models import Session

    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/auth/login", data=login_payload(), content_type="application/json")
    old_session = client.cookies[SESSION_COOKIE].value
    assert Session.objects.filter(session_key=old_session).exists()

    client.post("/api/auth/logout")
    assert not Session.objects.filter(session_key=old_session).exists()


@pytest.mark.django_db
def test_logout_does_not_affect_the_account(client):
    from django.contrib.auth.models import User

    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/auth/login", data=login_payload(), content_type="application/json")
    client.post("/api/auth/logout")

    assert User.objects.filter(is_active=True).count() == 1
    again = client.post(
        "/api/auth/login", data=login_payload(), content_type="application/json"
    )
    assert again.status_code == 200
    assert again.json()["username"] == "admin"
    assert client.get("/api/session").status_code == 200


@pytest.mark.django_db
def test_logout_without_login_is_accepted(client):
    response = client.post("/api/auth/logout")
    assert response.status_code == 200
    assert response.json()["status"] == "logged_out"
