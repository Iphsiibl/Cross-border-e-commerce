"""ACC-524：服务重启后原账号仍可用原口令登录，已退出会话的标识仍被拒绝。

对应规格：specs/platform/FR-087.yaml ACC-524。

本文件用真实提交模式（transaction=True）模拟重启：重启前后数据都落在同一个
本机数据库，重启只会丢弃连接，不会回滚已提交的数据。
"""

from __future__ import annotations

import pytest
from django.test import Client

from platform_helpers import SESSION_COOKIE, login_payload, setup_payload


@pytest.mark.django_db(transaction=True)
def test_logged_out_session_stays_rejected_after_restart(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/auth/login", data=login_payload(), content_type="application/json")
    old_session = client.cookies[SESSION_COOKIE].value
    client.post("/api/auth/logout")

    # 模拟服务重启：断开数据库连接并换一个全新的客户端。
    from django.db import connections

    connections.close_all()

    restarted = Client()
    restarted.cookies[SESSION_COOKIE] = old_session
    response = restarted.get("/api/session")
    assert response.status_code == 401
    assert "请先登录" in response.json()["detail"]


@pytest.mark.django_db(transaction=True)
def test_account_can_login_with_same_password_after_restart(client):
    from django.contrib.auth.models import User

    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/auth/login", data=login_payload(), content_type="application/json")
    client.post("/api/auth/logout")

    from django.db import connections

    connections.close_all()

    # 账号与工作区记录持久化在数据库，重启后仍在。
    assert User.objects.filter(username="admin").exists()
    assert User.objects.get(username="admin").check_password("Admin-Local-2026")

    restarted = Client()
    response = restarted.post(
        "/api/auth/login", data=login_payload(), content_type="application/json"
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["username"] == "admin"
    assert body["workspace"]["kind_label"] == "演示"
    assert body["shop"]["code"] == "US-01"
    assert body["source"] == "演示"


@pytest.mark.django_db(transaction=True)
def test_workspace_records_survive_restart(client):
    from workspaces.models import Shop, Workspace

    client.post("/api/setup", data=setup_payload(), content_type="application/json")

    from django.db import connections

    connections.close_all()

    workspace = Workspace.objects.get(code="DEMO")
    shop = Shop.objects.get(workspace=workspace)
    assert shop.code == "US-01"
    assert shop.currency == "USD"
