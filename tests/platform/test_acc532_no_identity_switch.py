"""ACC-532：业务工作区不提供切换到演示区身份或演示工作区的入口。

对应 FR-088 的 ACC-532：构造切换到演示区测试身份的请求被服务端拒绝并返回
HTTP 403，不建立演示身份的会话，不返回演示工作区的店铺、记录与汇总数；
拒绝理由可读且不泄露演示身份的口令与凭据。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from django.contrib.sessions.models import Session
from django.test import Client

from platform_scenarios import DEMO_WORKSPACE_CODE, login, two_workspaces

WEB_SRC = Path(__file__).resolve().parents[2] / "apps" / "platform" / "web" / "src"


@pytest.mark.django_db
def test_business_viewer_cannot_switch_to_demo_identity(two_workspaces):
    """构造切换到演示区身份的请求被拒，且不建立目标身份的会话。"""
    client = Client()
    assert (
        login(client, two_workspaces.business_viewer, two_workspaces.business_viewer_password).status_code == 200
    )
    sessions_before = Session.objects.count()

    response = client.post(
        "/api/auth/switch-identity",
        {"username": two_workspaces.admin_username, "workspace_code": DEMO_WORKSPACE_CODE},
        content_type="application/json",
    )

    assert response.status_code == 403, response.content
    body = response.json()
    assert set(body) == {"code", "detail"}
    assert body["code"] == "workspace_scope_mismatch"
    assert body["detail"]
    text = response.content.decode("utf-8")
    for fragment in ("US-01", "演示工作区", two_workspaces.admin_password, "platform_sessionid"):
        assert fragment not in text, fragment
    # 不建立演示身份的会话。
    assert Session.objects.count() == sessions_before
    # 不返回演示工作区的店铺、记录与汇总数。
    for key in ("items", "total", "shops", "accounts"):
        assert key not in body, key


@pytest.mark.django_db
def test_switch_request_without_workspace_code_is_still_denied(two_workspaces):
    """只给目标账号标识、不给工作区编号时同样被拒，且不建立目标身份的会话。"""
    client = Client()
    assert (
        login(client, two_workspaces.business_viewer, two_workspaces.business_viewer_password).status_code == 200
    )
    sessions_before = Session.objects.count()

    response = client.post(
        "/api/auth/switch-identity",
        {"username": two_workspaces.admin_username},
        content_type="application/json",
    )
    assert response.status_code == 403, response.content
    body = response.json()
    assert set(body) == {"code", "detail"}
    # 目标身份虽在本工作区内，但本版不提供身份切换入口，同样被拒。
    assert body["code"] == "identity_switch_not_available"
    assert body["detail"]
    assert Session.objects.count() == sessions_before
    for fragment in ("US-01", "演示工作区", two_workspaces.admin_password):
        assert fragment not in response.content.decode("utf-8"), fragment


@pytest.mark.django_db
def test_frontend_has_no_switch_entry_to_demo_identity():
    """业务工作区的页面不提供切换到演示区身份或演示工作区的入口。"""
    for source in WEB_SRC.rglob("*.vue"):
        text = source.read_text(encoding="utf-8")
        assert "switch-identity" not in text, source
        assert "切换到演示" not in text, source

    for source in WEB_SRC.rglob("*.js"):
        text = source.read_text(encoding="utf-8")
        assert "switch-identity" not in text, source
