"""业务工作区取值只来自本机显式配置。

复核反例：业务工作区的默认编号、店铺、站点、时区、币种与来源曾被自行填入
BUSINESS-01／US／America/Los_Angeles／USD／「本地录入」，而这些口径尚未确认
（开放问题 Q-231）。本文件固定：

- 业务工作区的每一项取值都必须来自本机显式配置，没有任何默认值。
- 缺配置时创建业务工作区被拒绝，响应说明缺配置，不写入任何业务事实。
- 配置齐备时，工作区与店铺记录逐字取配置值。
- 演示工作区不受影响：DEMO／US-01／US／America/Los_Angeles／USD／来源「演示」。
"""

from __future__ import annotations

import pytest
from django.test import Client, override_settings

from platform_helpers import SESSION_COOKIE, login_payload, setup_payload

BUSINESS_ENV = {
    "PLATFORM_BUSINESS_WORKSPACE_CODE": "OPS-01",
    "PLATFORM_BUSINESS_WORKSPACE_NAME": "运营工作区",
    "PLATFORM_BUSINESS_SHOP_CODE": "OPS-SHOP-01",
    "PLATFORM_BUSINESS_SITE": "CA",
    "PLATFORM_BUSINESS_TIMEZONE": "America/Vancouver",
    "PLATFORM_BUSINESS_CURRENCY": "CAD",
    "PLATFORM_BUSINESS_SOURCE_LABEL": "本机录入",
}

BUSINESS_TEMPLATE = {
    "code": "OPS-01",
    "display_name": "运营工作区",
    "shop_code": "OPS-SHOP-01",
    "site": "CA",
    "timezone": "America/Vancouver",
    "currency": "CAD",
    "source_label": "本机录入",
}


def test_business_template_has_no_builtin_defaults():
    """配置缺项时不得自行补默认值。"""
    from config.settings import build_business_workspace_template

    assert build_business_workspace_template({}) is None
    partial = dict(BUSINESS_ENV)
    partial.pop("PLATFORM_BUSINESS_CURRENCY")
    assert build_business_workspace_template(partial) is None
    assert build_business_workspace_template(BUSINESS_ENV) == BUSINESS_TEMPLATE


def test_business_template_reads_only_explicit_configuration():
    from config.settings import build_business_workspace_template

    template = build_business_workspace_template({**BUSINESS_ENV, "EXTRA": "ignored"})
    assert template == BUSINESS_TEMPLATE
    assert set(template) == set(BUSINESS_TEMPLATE)


@pytest.mark.django_db
def test_business_workspace_is_rejected_without_local_configuration(client):
    """缺配置时不得建出业务工作区，响应说明缺配置。"""
    from workspaces.models import Shop, Workspace

    response = client.post(
        "/api/setup",
        data=setup_payload(username="biz-admin", workspace_kind="business"),
        content_type="application/json",
    )
    assert response.status_code == 400, response.content
    body = response.json()
    assert body["code"] == "workspace_not_configured"
    assert "PLATFORM_BUSINESS" in body["detail"]

    assert Workspace.objects.count() == 0
    assert Shop.objects.count() == 0
    from django.contrib.auth.models import User

    assert not User.objects.filter(username="biz-admin").exists()


@pytest.mark.django_db
def test_demo_workspace_is_unaffected_by_missing_business_configuration(client):
    """演示工作区取值已确认，不受业务配置缺失影响。"""
    response = client.post("/api/setup", data=setup_payload(), content_type="application/json")
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["workspace"]["code"] == "DEMO"
    assert body["workspace"]["kind_label"] == "演示"
    assert body["shop"]["code"] == "US-01"
    assert body["shop"]["site"] == "US"
    assert body["shop"]["timezone"] == "America/Los_Angeles"
    assert body["shop"]["currency"] == "USD"
    assert body["source"] == "演示"


@pytest.mark.django_db
def test_business_workspace_uses_explicit_local_configuration(client):
    from workspaces.models import Shop, Workspace

    templates = {
        "demo": {
            "code": "DEMO",
            "display_name": "演示工作区",
            "shop_code": "US-01",
            "site": "US",
            "timezone": "America/Los_Angeles",
            "currency": "USD",
            "source_label": "演示",
        },
        "business": BUSINESS_TEMPLATE,
    }
    with override_settings(PLATFORM_WORKSPACE_TEMPLATES=templates):
        response = client.post(
            "/api/setup",
            data=setup_payload(username="biz-admin", workspace_kind="business"),
            content_type="application/json",
        )
        assert response.status_code == 201, response.content
        body = response.json()
        assert body["workspace"]["code"] == "OPS-01"
        assert body["workspace"]["display_name"] == "运营工作区"
        assert body["shop"]["code"] == "OPS-SHOP-01"
        assert body["shop"]["site"] == "CA"
        assert body["shop"]["timezone"] == "America/Vancouver"
        assert body["shop"]["currency"] == "CAD"
        assert body["source"] == "本机录入"

        workspace = Workspace.objects.get(code="OPS-01")
        assert workspace.kind == "business"
        assert Shop.objects.get(workspace=workspace).code == "OPS-SHOP-01"


@pytest.mark.django_db
@pytest.mark.parametrize("existing", [False, True])
def test_business_config_removed(client, existing, caplog):
    from django.contrib.auth.models import User
    from django.contrib.sessions.models import Session

    with override_settings(PLATFORM_WORKSPACE_TEMPLATES={"business": BUSINESS_TEMPLATE}):
        created = client.post("/api/setup", setup_payload(workspace_kind="business"),
                              content_type="application/json")
        assert created.status_code == 201
        assert client.post("/api/auth/login", login_payload(), content_type="application/json").status_code == 200
    last_login = User.objects.get().last_login
    fresh = Client(raise_request_exception=False)
    client.raise_request_exception = False
    with override_settings(PLATFORM_WORKSPACE_TEMPLATES={"business": None}):
        if existing:
            response = client.get("/api/session")
        else:
            response = fresh.post("/api/auth/login", login_payload(), content_type="application/json")
    assert response.status_code == 403
    assert response.json()["code"] == "workspace_not_configured"
    assert "配置" in response.json()["detail"]
    assert set(response.json()) == {"code", "detail"}
    for value in ("Traceback", "AttributeError", "PLATFORM_", "OPS-01"):
        assert value not in response.content.decode() + caplog.text
    assert SESSION_COOKIE not in fresh.cookies
    assert Session.objects.count() == 1
    assert User.objects.get().last_login == last_login
