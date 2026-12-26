"""ACC-530：在四种载体里显式写入目标工作区编号，一律被拒。

对应 FR-088 的 ACC-530 与口径 Q-242：

- 查询参数、URL 路径、请求头与请求体里显式写入目标工作区的稳定编号时，
  请求参数不改变服务端会话绑定的角色、工作区与店铺判定。
- 显式指定他人工作区一律拒绝，返回 HTTP 403，并与 ACC-528、ACC-529 共用同一
  越权原因码（工作区范围不匹配）。
- 指定不存在或已失效的工作区编号同样被拒绝，不得回退为全量读取，
  也不得返回被指定工作区的任何内容与汇总数。
"""

from __future__ import annotations

import pytest
from django.test import Client

from platform_scenarios import (
    BUSINESS_WORKSPACE_CODE,
    DEMO_WORKSPACE_CODE,
    login,
    two_workspaces,
)


@pytest.mark.django_db
def test_explicit_workspace_code_in_every_carrier_is_denied(two_workspaces):
    """查询参数、URL 路径、请求头与请求体四种载体一律 403，原因码相同。"""
    client = Client()
    assert login(client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200

    responses = [
        ("查询参数", client.get("/api/shops", {"workspace": BUSINESS_WORKSPACE_CODE})),
        ("URL 路径", client.get(f"/api/workspaces/{BUSINESS_WORKSPACE_CODE}/shops")),
        ("请求头", client.get("/api/shops", headers={"X-Workspace": BUSINESS_WORKSPACE_CODE})),
        (
            "请求体",
            client.post(
                "/api/accounts",
                {
                    "username": "t602-forged",
                    "password": "Nutmeg-2246-Synthetic",
                    "role": "viewer",
                    "workspace_code": BUSINESS_WORKSPACE_CODE,
                    "shop_code": "US-02",
                },
                content_type="application/json",
            ),
        ),
    ]

    codes = set()
    for label, response in responses:
        assert response.status_code == 403, (label, response.content)
        body = response.json()
        assert body["code"] == "workspace_scope_mismatch", (label, body)
        codes.add(body["code"])
    assert len(codes) == 1


@pytest.mark.django_db
def test_reverse_direction_explicit_workspace_code_is_denied(two_workspaces):
    """业务工作区的查看者指定演示工作区，同样被拒。"""
    client = Client()
    assert (
        login(client, two_workspaces.business_viewer, two_workspaces.business_viewer_password).status_code == 200
    )

    response = client.get("/api/shops", {"workspace": DEMO_WORKSPACE_CODE})
    assert response.status_code == 403, response.content
    assert response.json()["code"] == "workspace_scope_mismatch"


@pytest.mark.django_db
def test_unknown_workspace_code_is_denied(two_workspaces):
    """指定不存在的工作区编号同样被拒绝，不回退为全量读取。"""
    client = Client()
    assert login(client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200

    response = client.get("/api/shops", {"workspace": "WS-NOT-EXIST"})
    assert response.status_code == 403, response.content
    body = response.json()
    assert body["code"] == "workspace_scope_mismatch"
    assert set(body) == {"code", "detail"}
    assert "items" not in body and "total" not in body


@pytest.mark.django_db
def test_inactive_workspace_code_is_denied(two_workspaces):
    """指定已失效的工作区编号同样被拒绝。"""
    from workspaces.models import Workspace

    Workspace.objects.filter(code=BUSINESS_WORKSPACE_CODE).update(is_active=False)

    client = Client()
    assert login(client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200

    response = client.get("/api/shops", {"workspace": BUSINESS_WORKSPACE_CODE})
    assert response.status_code == 403, response.content
    assert response.json()["code"] == "workspace_scope_mismatch"


@pytest.mark.django_db
def test_denied_request_returns_no_content_or_count(two_workspaces):
    """被拒绝的请求不返回任何内容与汇总数。"""
    client = Client()
    assert login(client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200

    response = client.get("/api/summary", {"workspace": BUSINESS_WORKSPACE_CODE})
    assert response.status_code == 403
    body = response.json()
    assert set(body) == {"code", "detail"}
    for key in ("shops", "accounts", "records", "items", "total"):
        assert key not in body, key
