"""Q-231 首次创建业务工作区。显式表单与环境配置严格分开。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.contrib.auth.models import User
from django.db import connections
from django.test import Client

from accounts.models import ErpGrant, SetupState, WarehouseGrant, WorkspaceMembership
from platform_helpers import login_payload, setup_payload
from workspaces.models import Shop, Workspace


VALUES = dict(code="LOCAL-01", display_name="本机运营", shop_code="CA-07", site="CA",
              timezone="America/Vancouver", currency="CAD", source_label="合成手工记录")
OTHER = dict(code="OTHER", display_name="另一组取值", shop_code="JP-01", site="JP",
             timezone="Asia/Tokyo", currency="JPY", source_label="其他来源")


def setup(client, values, *, kind="business", **extra):
    payload = setup_payload(workspace_kind=kind) | dict(workspace_values=values) | extra
    return client.post("/api/setup", payload, content_type="application/json")


@pytest.mark.django_db
@pytest.mark.parametrize("template", [None, OTHER])
def test_explicit_values_survive_login_without_implicit_grants(client, settings, template):
    settings.PLATFORM_WORKSPACE_TEMPLATES = {"business": template}
    response = setup(client, VALUES, role="finance", shops=[VALUES["shop_code"]])
    assert response.status_code == 201
    body = response.json()
    assert body["workspace_kind"] == "business" and body["role"] == "admin"
    assert body["workspace"]["code"] == VALUES["code"]
    assert body["workspace"]["display_name"] == VALUES["display_name"]
    assert body["shop"]["code"] == VALUES["shop_code"]
    for key in ("site", "timezone", "currency"):
        assert body["shop"][key] == body["workspace"][key] == VALUES[key]
    assert body["source"] == Workspace.objects.get().source_label == VALUES["source_label"]
    assert not WorkspaceMembership.objects.get().shops.exists()
    assert not WarehouseGrant.objects.exists() and not ErpGrant.objects.exists()
    settings.PLATFORM_WORKSPACE_TEMPLATES = {"business": None}
    login = client.post("/api/auth/login", login_payload(), content_type="application/json")
    assert login.status_code == 200 and login.json()["source"] == VALUES["source_label"]
    assert client.get("/api/session").json()["source"] == VALUES["source_label"]
    # 已关闭的入口不再根据表单内容返回校验差异。
    for values in (None, OTHER):
        conflict = setup(client, values)
        assert conflict.status_code == 409 and conflict.json()["code"] == "admin_exists"
    assert Workspace.objects.get().code == VALUES["code"] and Shop.objects.count() == 1


@pytest.mark.django_db
def test_invalid_explicit_form_never_falls_back_or_leaks(client, settings, caplog):
    settings.PLATFORM_WORKSPACE_TEMPLATES = {"business": OTHER}
    invalid = [None, [], True, "private", {}, VALUES | {"roles": ["admin"]}]
    for key in VALUES:
        invalid.append({k: v for k, v in VALUES.items() if k != key})
        invalid.extend(VALUES | {key: v} for v in (" ", None, 7, ["private"], "a\x00b", "a\nb"))
    limits = dict(code=32, display_name=64, shop_code=32, site=16, timezone=64, source_label=64)
    invalid.extend(VALUES | {key: "x" * (limit + 1)} for key, limit in limits.items())
    invalid.extend(VALUES | {"currency": v} for v in ("US", "USD1", "usd", "US1", "ＵＳＤ"))
    invalid.extend(VALUES | {"timezone": v} for v in ("private/unknown", "../private", "/private"))
    for form in invalid:
        response = setup(client, form)
        assert response.status_code == 400 and response.json()["code"] == "invalid_input"
        assert not any(value in response.content.decode() for value in ("private", VALUES["source_label"]))
    assert not any(value in caplog.text for value in ("private", VALUES["source_label"]))
    assert not User.objects.exists() and not SetupState.objects.exists()
    assert not Workspace.objects.exists() and not Shop.objects.exists()


@pytest.mark.django_db
def test_demo_cannot_be_overridden_or_consume_setup_slot(client):
    assert setup(client, VALUES, kind="demo").status_code == 400
    assert not SetupState.objects.exists() and not User.objects.exists()
    response = client.post("/api/setup", setup_payload(), content_type="application/json")
    assert response.status_code == 201 and response.json()["workspace"]["code"] == "DEMO"


@pytest.mark.django_db(transaction=True)
def test_concurrent_explicit_setup_does_not_mix_values(settings):
    settings.PLATFORM_WORKSPACE_TEMPLATES = {"business": None}
    start = Barrier(2)

    def create(values):
        try:
            start.wait(timeout=15)
            # 两个合成账号都必须先通过口令相似度校验，才能验证同一创建闸门。
            response = setup(Client(), values, username="admin-" + values["code"], password="Setup-M2-Parallel-2026!")
            return response.status_code, values
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(create, [VALUES, OTHER]))
    assert sorted(status for status, _ in outcomes) == [201, 409]
    winner = next(values for status, values in outcomes if status == 201)
    assert User.objects.get().username == "admin-" + winner["code"]
    assert Workspace.objects.get().source_label == winner["source_label"]
    assert Shop.objects.get().code == winner["shop_code"]
    assert SetupState.objects.count() == 1
