"""ACC-525：浏览器请求语言不改变工作区站点、币种与演示店铺。

对应规格：specs/platform/FR-087.yaml ACC-525。
"""

from __future__ import annotations

import pytest
from django.utils import translation

from platform_helpers import login_payload, setup_payload

LANGUAGES = ["zh-CN", "en-US", "de-DE", "ja-JP"]


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_login_payload_is_identical_across_request_languages(client, language):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    response = client.post(
        "/api/auth/login",
        data=login_payload(),
        content_type="application/json",
        headers={"accept-language": language},
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["shop"]["site"] == "US"
    assert body["shop"]["currency"] == "USD"
    assert body["shop"]["code"] == "US-01"
    assert body["shop"]["timezone"] == "America/Los_Angeles"
    assert body["workspace"]["kind_label"] == "演示"


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_session_payload_is_identical_across_request_languages(client, language):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/auth/login", data=login_payload(), content_type="application/json")
    response = client.get("/api/session", headers={"accept-language": language})
    assert response.status_code == 200
    body = response.json()
    assert body["shop"]["site"] == "US"
    assert body["shop"]["currency"] == "USD"
    assert body["shop"]["code"] == "US-01"
    assert body["shop"]["timezone"] == "America/Los_Angeles"


@pytest.mark.django_db
def test_request_language_does_not_change_active_language(client):
    """应用不安装 LocaleMiddleware，请求语言不会切换服务端语言。"""
    from django.conf import settings

    assert "django.middleware.locale.LocaleMiddleware" not in settings.MIDDLEWARE
    client.get("/api/session", headers={"accept-language": "en-US"})
    assert translation.get_language() == settings.LANGUAGE_CODE


@pytest.mark.django_db
def test_workspace_values_come_from_local_configuration(client):
    """站点、时区、币种取本机显式配置，与浏览器语言无关。"""
    from django.conf import settings

    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/auth/login", data=login_payload(), content_type="application/json")
    body = client.get("/api/session").json()
    assert body["shop"]["site"] == settings.PLATFORM_DEMO_SITE
    assert body["shop"]["currency"] == settings.PLATFORM_DEMO_CURRENCY
    assert body["shop"]["timezone"] == settings.PLATFORM_DEMO_TIMEZONE
    assert body["shop"]["code"] == settings.PLATFORM_DEMO_SHOP_CODE
