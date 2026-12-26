"""ACC-528 与 ACC-529：两个方向的跨工作区访问一律被拒。

- ACC-528：绑定演示工作区的查看者请求业务工作区的店铺、仓库、账号与汇总接口，
  服务端一律返回 HTTP 403，不建立新会话；响应不含记录内容、店铺或仓库名称、
  账号标识与任何汇总数；拒绝响应与访问日志不含口令、口令摘要、会话凭据、
  内部堆栈与内部配置。记录资源分支由 T-605 承接，不在本任务交付面内。
- ACC-529：绑定业务工作区的查看者请求演示工作区的资源同样被拒；两个方向的
  拒绝理由一致并指明工作区范围不匹配；拒绝路径不产生业务写入与账号变更。
"""

from __future__ import annotations

import pytest
from django.contrib.sessions.models import Session
from django.test import Client

from platform_scenarios import (
    BUSINESS_SHOP_CODE,
    BUSINESS_WORKSPACE_CODE,
    DEMO_SHOP_CODE,
    DEMO_WORKSPACE_CODE,
    login,
    two_workspaces,
)

FORBIDDEN_FRAGMENTS = (
    "US-01",
    "US-02",
    "演示工作区",
    "运营工作区",
    "t602-demo-viewer",
    "t602-biz-viewer",
)


def _denied_requests(client: Client, workspace_code: str, shop_code: str) -> list[tuple[str, object]]:
    """对目标工作区的各类受保护读取，返回 (说明, 响应) 列表。"""
    return [
        ("店铺列表", client.get("/api/shops", {"workspace": workspace_code})),
        ("店铺详情", client.get(f"/api/shops/{shop_code}")),
        ("店铺路径", client.get(f"/api/workspaces/{workspace_code}/shops")),
        ("仓库列表", client.get("/api/warehouses", {"workspace": workspace_code})),
        ("账号列表", client.get("/api/accounts", {"workspace": workspace_code})),
        ("汇总接口", client.get("/api/summary", {"workspace": workspace_code})),
        ("工作区详情", client.get(f"/api/workspaces/{workspace_code}")),
    ]


@pytest.mark.django_db
def test_demo_viewer_is_denied_business_workspace_resources(two_workspaces, caplog):
    """演示工作区的查看者请求业务工作区资源：一律 403，响应与日志不泄露内容与汇总数。"""
    client = Client()
    assert login(client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200

    sessions_before = Session.objects.count()
    caplog.clear()
    for label, response in _denied_requests(client, BUSINESS_WORKSPACE_CODE, BUSINESS_SHOP_CODE):
        assert response.status_code == 403, (label, response.content)
        body = response.json()
        assert set(body) == {"code", "detail"}, (label, body)
        assert body["code"] == "workspace_scope_mismatch", (label, body)
        text = response.content.decode("utf-8")
        for fragment in FORBIDDEN_FRAGMENTS:
            assert fragment not in text, (label, fragment, text)

    # 不建立新会话。
    assert Session.objects.count() == sessions_before

    # 访问日志不含口令、口令摘要、会话凭据、内部堆栈与内部配置。
    log_text = caplog.text
    assert log_text, "越权拒绝必须留下可核对的访问日志。"
    for secret in (
        two_workspaces.demo_viewer_password,
        "platform_sessionid",
        "Traceback",
        "PLATFORM_",
    ):
        assert secret not in log_text, secret


@pytest.mark.django_db
def test_business_viewer_is_denied_demo_workspace_resources(two_workspaces):
    """业务工作区的查看者请求演示工作区资源：同样 403。"""
    client = Client()
    assert (
        login(client, two_workspaces.business_viewer, two_workspaces.business_viewer_password).status_code == 200
    )

    for label, response in _denied_requests(client, DEMO_WORKSPACE_CODE, DEMO_SHOP_CODE):
        assert response.status_code == 403, (label, response.content)
        body = response.json()
        assert set(body) == {"code", "detail"}, (label, body)
        assert body["code"] == "workspace_scope_mismatch", (label, body)
        text = response.content.decode("utf-8")
        for fragment in FORBIDDEN_FRAGMENTS:
            assert fragment not in text, (label, fragment, text)


@pytest.mark.django_db
def test_both_directions_share_the_same_readable_reason(two_workspaces):
    """两个方向的拒绝理由一致，并指明工作区范围不匹配。"""
    demo_client = Client()
    login(demo_client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password)
    business_client = Client()
    login(business_client, two_workspaces.business_viewer, two_workspaces.business_viewer_password)

    demo_denied = demo_client.get("/api/shops", {"workspace": BUSINESS_WORKSPACE_CODE})
    business_denied = business_client.get("/api/shops", {"workspace": DEMO_WORKSPACE_CODE})

    assert demo_denied.status_code == 403
    assert business_denied.status_code == 403
    assert demo_denied.json()["detail"] == business_denied.json()["detail"]
    assert "工作区" in demo_denied.json()["detail"]
    assert "不匹配" in demo_denied.json()["detail"]


@pytest.mark.django_db
def test_denied_path_produces_no_write_and_no_account_change(two_workspaces):
    """拒绝路径不产生业务写入与账号变更。"""
    from accounts.models import AccountProfile, WorkspaceMembership
    from workspaces.models import Shop, Workspace

    counts_before = (
        Workspace.objects.count(),
        Shop.objects.count(),
        AccountProfile.objects.count(),
        WorkspaceMembership.objects.count(),
    )

    client = Client()
    assert login(client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200
    for _label, response in _denied_requests(client, BUSINESS_WORKSPACE_CODE, BUSINESS_SHOP_CODE):
        assert response.status_code == 403

    counts_after = (
        Workspace.objects.count(),
        Shop.objects.count(),
        AccountProfile.objects.count(),
        WorkspaceMembership.objects.count(),
    )
    assert counts_after == counts_before
