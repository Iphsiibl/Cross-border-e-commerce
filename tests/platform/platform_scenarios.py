"""T-602 的跨工作区场景夹具。

本模块只提供共享数据与搭场景的动作，不含断言。单独成模块，避免整仓回归时
与其他目录的同名导入冲突（与 platform_helpers.py 同理）。

场景（对应 ACC-527～534）：

- 演示工作区 DEMO 由首次创建流程建立，默认店铺 US-01；演示查看者显式绑定 DEMO 与 US-01。
- 业务工作区 OPS-01 由管理员在已登录状态下建立，默认店铺 US-02；业务查看者显式绑定
  OPS-01 与 US-02。管理员创建后自动成为该工作区的管理员成员（Q-230）。
- 业务工作区的每一项取值都取自本机显式配置，没有任何默认值（Q-231）。

账号口令与标识都是合成数据，只用于本机测试。
"""

from __future__ import annotations

import pytest
from django.test import Client, override_settings

from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, login_payload, setup_payload

DEMO_WORKSPACE_CODE = "DEMO"
DEMO_SHOP_CODE = "US-01"
BUSINESS_WORKSPACE_CODE = "OPS-01"
BUSINESS_SHOP_CODE = "US-02"

DEMO_VIEWER = "t602-demo-viewer"
DEMO_VIEWER_PASSWORD = "Kaleido-7741-Synthetic"
BUSINESS_VIEWER = "t602-biz-viewer"
BUSINESS_VIEWER_PASSWORD = "Marigold-8823-Synthetic"

DEMO_TEMPLATE = {
    "code": DEMO_WORKSPACE_CODE,
    "display_name": "演示工作区",
    "shop_code": DEMO_SHOP_CODE,
    "site": "US",
    "timezone": "America/Los_Angeles",
    "currency": "USD",
    "source_label": "演示",
}

BUSINESS_TEMPLATE = {
    "code": BUSINESS_WORKSPACE_CODE,
    "display_name": "运营工作区",
    "shop_code": BUSINESS_SHOP_CODE,
    "site": "CA",
    "timezone": "America/Vancouver",
    "currency": "CAD",
    "source_label": "本机录入",
}

WORKSPACE_TEMPLATES = {"demo": DEMO_TEMPLATE, "business": BUSINESS_TEMPLATE}


class Scenario:
    """已搭好的两工作区场景。"""

    def __init__(self) -> None:
        self.demo_workspace_code = DEMO_WORKSPACE_CODE
        self.demo_shop_code = DEMO_SHOP_CODE
        self.business_workspace_code = BUSINESS_WORKSPACE_CODE
        self.business_shop_code = BUSINESS_SHOP_CODE
        self.admin_username = ADMIN_USERNAME
        self.admin_password = ADMIN_PASSWORD
        self.demo_viewer = DEMO_VIEWER
        self.demo_viewer_password = DEMO_VIEWER_PASSWORD
        self.business_viewer = BUSINESS_VIEWER
        self.business_viewer_password = BUSINESS_VIEWER_PASSWORD


def login(client: Client, username: str, password: str):
    """登录并返回响应。"""
    return client.post(
        "/api/auth/login",
        {"username": username, "password": password},
        content_type="application/json",
    )


def admin_client() -> Client:
    """只完成首次创建管理员的客户端。"""
    client = Client()
    created = client.post("/api/setup", setup_payload(), content_type="application/json")
    assert created.status_code == 201, created.content
    signed_in = login(client, ADMIN_USERNAME, ADMIN_PASSWORD)
    assert signed_in.status_code == 200, signed_in.content
    return client


def create_workspace(client: Client, kind: str = "business", **extra):
    """管理员在已登录状态下建立工作区。"""
    payload = {"workspace_kind": kind}
    payload.update(extra)
    return client.post("/api/workspaces", payload, content_type="application/json")


def create_account(
    client: Client,
    *,
    username: str,
    password: str,
    workspace_code: str,
    shop_code: str,
    role: str = "viewer",
):
    """管理员显式绑定角色、工作区与店铺后建立账号。"""
    payload = {
        "username": username,
        "password": password,
        "role": role,
        "workspace_code": workspace_code,
        "shop_code": shop_code,
    }
    return client.post("/api/accounts", payload, content_type="application/json")


def build_two_workspaces() -> Scenario:
    """搭出「演示工作区 + 业务工作区」与两个查看者账号。

    调用方必须已经处在 PLATFORM_WORKSPACE_TEMPLATES 被显式配置的作用域内。
    """
    client = admin_client()

    workspace = create_workspace(client, "business")
    assert workspace.status_code == 201, workspace.content

    demo_viewer = create_account(
        client,
        username=DEMO_VIEWER,
        password=DEMO_VIEWER_PASSWORD,
        workspace_code=DEMO_WORKSPACE_CODE,
        shop_code=DEMO_SHOP_CODE,
    )
    assert demo_viewer.status_code == 201, demo_viewer.content

    business_viewer = create_account(
        client,
        username=BUSINESS_VIEWER,
        password=BUSINESS_VIEWER_PASSWORD,
        workspace_code=BUSINESS_WORKSPACE_CODE,
        shop_code=BUSINESS_SHOP_CODE,
    )
    assert business_viewer.status_code == 201, business_viewer.content

    return Scenario()


@pytest.fixture
def two_workspaces():
    """已搭好两个工作区与两个查看者账号的场景。"""
    with override_settings(PLATFORM_WORKSPACE_TEMPLATES=dict(WORKSPACE_TEMPLATES)):
        yield build_two_workspaces()


@pytest.fixture
def business_configured():
    """本机显式配置齐备的业务工作区模板。"""
    with override_settings(PLATFORM_WORKSPACE_TEMPLATES=dict(WORKSPACE_TEMPLATES)):
        yield BUSINESS_TEMPLATE
