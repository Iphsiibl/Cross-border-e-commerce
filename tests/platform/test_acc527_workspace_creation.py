"""ACC-527：第二个工作区的建立、成员关系与两套店铺集合互不合并。

对应 FR-088 的 ACC-527 与口径 Q-227、Q-230、Q-231、Q-246：

- 管理员在已登录状态下建立业务工作区，返回稳定编号、显示名与「业务」标记。
- 业务工作区的编号、显示名、站点、时区、币种与来源标注一律取本机显式配置，
  没有任何默认值；缺必需取值时拒绝创建且不写入任何业务事实（Q-231）。
- 演示工作区的编号、显示名、标记与店铺 US-01 不变。
- 两个方向的断言主体都是显式绑定工作区的查看者账号（Q-246）。
- 管理员创建业务工作区后自动成为该工作区的管理员成员，可见该工作区的店仓与账号，
  不设该工作区的独立管理员账号；同一管理员可同时属于多个工作区（Q-230）。
"""

from __future__ import annotations

import pytest
from django.test import Client, override_settings

from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME
from platform_scenarios import (
    BUSINESS_SHOP_CODE,
    BUSINESS_TEMPLATE,
    BUSINESS_WORKSPACE_CODE,
    DEMO_SHOP_CODE,
    DEMO_WORKSPACE_CODE,
    WORKSPACE_TEMPLATES,
    admin_client,
    create_workspace,
    login,
    two_workspaces,
)


@pytest.mark.django_db
def test_admin_creates_business_workspace_with_explicit_local_values():
    """业务工作区按本机显式配置建立，返回稳定编号、显示名与「业务」标记。"""
    with override_settings(PLATFORM_WORKSPACE_TEMPLATES=dict(WORKSPACE_TEMPLATES)):
        client = admin_client()
        response = create_workspace(client, "business")

    assert response.status_code == 201, response.content
    body = response.json()
    assert body["workspace"]["code"] == BUSINESS_TEMPLATE["code"]
    assert body["workspace"]["display_name"] == BUSINESS_TEMPLATE["display_name"]
    assert body["workspace"]["kind"] == "business"
    assert body["workspace"]["kind_label"] == "业务"
    assert body["workspace"]["site"] == BUSINESS_TEMPLATE["site"]
    assert body["workspace"]["timezone"] == BUSINESS_TEMPLATE["timezone"]
    assert body["workspace"]["currency"] == BUSINESS_TEMPLATE["currency"]
    assert body["shop"]["code"] == BUSINESS_SHOP_CODE


@pytest.mark.django_db
def test_business_workspace_is_rejected_without_local_configuration():
    """缺必需配置时拒绝创建，不创建工作区记录，也不写入任何业务事实（Q-231）。"""
    from workspaces.models import Shop, Workspace

    with override_settings(PLATFORM_WORKSPACE_TEMPLATES={"demo": WORKSPACE_TEMPLATES["demo"]}):
        client = admin_client()
        response = create_workspace(client, "business")

    assert response.status_code == 400, response.content
    body = response.json()
    assert body["code"] == "workspace_not_configured"
    assert "PLATFORM_BUSINESS" in body["detail"]

    assert Workspace.objects.filter(kind="business").count() == 0
    assert Shop.objects.filter(code=BUSINESS_SHOP_CODE).count() == 0
    assert Workspace.objects.filter(code=DEMO_WORKSPACE_CODE).count() == 1


@pytest.mark.django_db
def test_demo_workspace_is_untouched_by_business_creation():
    """建立业务工作区后，演示工作区的编号、显示名、标记与店铺 US-01 不变。"""
    from workspaces.models import Shop, Workspace

    with override_settings(PLATFORM_WORKSPACE_TEMPLATES=dict(WORKSPACE_TEMPLATES)):
        client = admin_client()
        before = Workspace.objects.get(code=DEMO_WORKSPACE_CODE)
        snapshot = (before.code, before.display_name, before.kind)

        assert create_workspace(client, "business").status_code == 201

        after = Workspace.objects.get(code=DEMO_WORKSPACE_CODE)
        assert (after.code, after.display_name, after.kind) == snapshot
        shop = Shop.objects.get(workspace=after)
        assert shop.code == DEMO_SHOP_CODE
        assert shop.site == "US"
        assert shop.currency == "USD"


@pytest.mark.django_db
def test_two_workspace_shop_sets_never_merge(two_workspaces):
    """两个查看者各自只看到本工作区的店铺，两边集合互不合并、互不包含。"""
    demo_client = Client()
    assert login(demo_client, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password).status_code == 200
    business_client = Client()
    assert (
        login(business_client, two_workspaces.business_viewer, two_workspaces.business_viewer_password).status_code
        == 200
    )

    demo_shops = demo_client.get("/api/shops")
    business_shops = business_client.get("/api/shops")
    assert demo_shops.status_code == 200, demo_shops.content
    assert business_shops.status_code == 200, business_shops.content

    demo_codes = {item["code"] for item in demo_shops.json()["items"]}
    business_codes = {item["code"] for item in business_shops.json()["items"]}
    assert demo_codes == {DEMO_SHOP_CODE}
    assert business_codes == {BUSINESS_SHOP_CODE}
    assert demo_codes & business_codes == set()
    assert business_codes - demo_codes == business_codes
    assert demo_codes - business_codes == demo_codes


@pytest.mark.django_db
def test_workspace_creator_becomes_admin_member_without_separate_admin(two_workspaces):
    """创建者自动成为该工作区的管理员成员，可见其店仓与账号，不设独立管理员账号（Q-230）。"""
    from accounts.models import AccountProfile, WorkspaceMembership

    memberships = WorkspaceMembership.objects.filter(
        account__user__username=ADMIN_USERNAME
    ).order_by("workspace__code")
    assert [(item.workspace.code, item.role) for item in memberships] == [
        (DEMO_WORKSPACE_CODE, "admin"),
        (BUSINESS_WORKSPACE_CODE, "admin"),
    ]

    # 该工作区不设独立管理员账号：业务工作区的管理员成员只有创建者本人。
    business_admins = AccountProfile.objects.filter(
        workspace_memberships__workspace__code=BUSINESS_WORKSPACE_CODE,
        workspace_memberships__role="admin",
    )
    assert [item.user.username for item in business_admins] == [ADMIN_USERNAME]

    # 同一管理员可同时属于多个工作区。
    assert (
        AccountProfile.objects.get(user__username=ADMIN_USERNAME)
        .workspace_memberships.filter(is_active=True)
        .count()
        == 2
    )


@pytest.mark.django_db
def test_admin_sees_its_own_member_workspace_shops_and_accounts(two_workspaces):
    """管理员作为业务工作区成员，可见该工作区的店仓与账号。"""
    client = Client()
    assert login(client, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200

    shops = client.get("/api/shops", {"workspace": BUSINESS_WORKSPACE_CODE})
    assert shops.status_code == 200, shops.content
    assert {item["code"] for item in shops.json()["items"]} == {BUSINESS_SHOP_CODE}

    accounts = client.get("/api/accounts", {"workspace": BUSINESS_WORKSPACE_CODE})
    assert accounts.status_code == 200, accounts.content
    usernames = {item["username"] for item in accounts.json()["items"]}
    assert ADMIN_USERNAME in usernames
    assert two_workspaces.business_viewer in usernames
    # 另一工作区的查看者不在业务工作区的账号集合里。
    assert two_workspaces.demo_viewer not in usernames


@pytest.mark.django_db
def test_platform_offers_no_workspace_switch_entry():
    """平台不提供在多个工作区之间切换的入口（Q-230）。

    工作区作用域只来自服务端会话：接口没有切换工作区的入口，页面也不提供切换控件。
    """
    from django.urls import get_resolver

    def iter_routes(resolver):
        for pattern in resolver.url_patterns:
            yield str(pattern.pattern)
            if hasattr(pattern, "url_patterns"):
                yield from iter_routes(pattern)

    for route in iter_routes(get_resolver()):
        lowered = route.lower()
        assert "switch-workspace" not in lowered, route
        assert "workspace/switch" not in lowered, route
        assert "switch_workspace" not in lowered, route

    from pathlib import Path

    web_dir = Path(__file__).resolve().parents[2] / "apps" / "platform" / "web" / "src"
    for source in web_dir.rglob("*.vue"):
        text = source.read_text(encoding="utf-8")
        assert "切换工作区" not in text, source
        assert "switch-workspace" not in text, source
