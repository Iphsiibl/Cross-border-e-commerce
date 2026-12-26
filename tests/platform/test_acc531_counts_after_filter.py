"""ACC-531：计数与汇总在授权过滤之后产生。

对应 FR-088 的 ACC-531 与口径 Q-245：

- 两个工作区各有 1 个店铺时，两个查看者查询到的店铺计数都是 1，不出现跨工作区相加。
- 账号计数与账号列表取同一集合（本工作区的账号记录集合），计数口径为本工作区的
  启用账号数，已停用账号不计入计数；列表默认只显示启用账号，可另开含停用账号的开关；
  工作区创建者计入其中；不含另一工作区的账号。
- 被拒绝的请求不返回任何计数。
"""

from __future__ import annotations

import pytest
from django.test import Client

from platform_scenarios import (
    BUSINESS_WORKSPACE_CODE,
    DEMO_WORKSPACE_CODE,
    create_account,
    login,
    two_workspaces,
)


@pytest.mark.django_db
def test_shop_count_is_scoped_to_own_workspace(two_workspaces):
    """两个工作区的店铺计数各为 1，不出现相加。"""
    demo_client = Client()
    login(demo_client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password)
    business_client = Client()
    login(business_client, two_workspaces.business_viewer, two_workspaces.business_viewer_password)

    demo_body = demo_client.get("/api/shops").json()
    business_body = business_client.get("/api/shops").json()

    assert demo_body["total"] == 1
    assert business_body["total"] == 1
    # 不出现跨工作区相加的 2 或其他合并值。
    assert demo_body["total"] != 2
    assert business_body["total"] != 2


@pytest.mark.django_db
def test_account_count_and_list_share_the_same_set(two_workspaces):
    """账号计数与列表取同一集合，只统计本工作区的启用账号。"""
    demo_client = Client()
    login(demo_client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password)
    business_client = Client()
    login(business_client, two_workspaces.business_viewer, two_workspaces.business_viewer_password)

    demo_body = demo_client.get("/api/accounts").json()
    business_body = business_client.get("/api/accounts").json()

    demo_names = {item["username"] for item in demo_body["items"]}
    business_names = {item["username"] for item in business_body["items"]}

    # 工作区创建者计入本工作区的账号集合。
    assert two_workspaces.admin_username in demo_names
    assert two_workspaces.admin_username in business_names
    # 另一工作区的查看者不计入。
    assert two_workspaces.business_viewer not in demo_names
    assert two_workspaces.demo_viewer not in business_names
    assert demo_body["total"] == len(demo_names)
    assert business_body["total"] == len(business_names)


@pytest.mark.django_db
def test_disabled_account_is_not_counted_but_can_be_listed(two_workspaces):
    """已停用账号不计入计数，列表默认只显示启用账号，开关打开后可列出停用账号。"""
    from accounts.models import AccountProfile

    admin = Client()
    assert login(admin, two_workspaces.admin_username, two_workspaces.admin_password).status_code == 200
    created = create_account(
        admin,
        username="t602-disabled-viewer",
        password="Coriander-5519-Synthetic",
        workspace_code=DEMO_WORKSPACE_CODE,
        shop_code="US-01",
    )
    assert created.status_code == 201, created.content
    AccountProfile.objects.filter(user__username="t602-disabled-viewer").update(is_active=False)

    demo_client = Client()
    assert login(demo_client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200

    default_body = demo_client.get("/api/accounts").json()
    assert "t602-disabled-viewer" not in {item["username"] for item in default_body["items"]}

    with_disabled = demo_client.get("/api/accounts", {"include_disabled": "1"}).json()
    listed = {item["username"] for item in with_disabled["items"]}
    assert "t602-disabled-viewer" in listed
    # 计数口径仍是本工作区的启用账号数，已停用账号不计入。
    assert with_disabled["total"] == default_body["total"]
    assert with_disabled["total"] == len(
        [item for item in with_disabled["items"] if item.get("enabled")]
    )


@pytest.mark.django_db
def test_denied_request_returns_no_count(two_workspaces):
    """被拒绝的请求不返回任何计数。"""
    client = Client()
    assert login(client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200

    for path in ("/api/shops", "/api/accounts", "/api/summary"):
        response = client.get(path, {"workspace": BUSINESS_WORKSPACE_CODE})
        assert response.status_code == 403, (path, response.content)
        body = response.json()
        assert set(body) == {"code", "detail"}
        for key in ("total", "items", "shops", "accounts"):
            assert key not in body, (path, key)
