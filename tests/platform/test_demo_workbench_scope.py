"""T-604：工作台范围、演示身份与原账号权限必须在同一个请求中一致。"""
import pytest
from django.test import Client

from accounts.models import WorkspaceMembership
from platform_helpers import ADMIN_USERNAME, ADMIN_PASSWORD
from platform_scenarios import admin_client, login
from workspaces.models import Shop, Workspace

pytestmark = pytest.mark.django_db
OPERATOR = "demo-operator"


def post(client, path, **payload):
    return client.post("/api/" + path, payload, content_type="application/json")


def denied(response):
    assert response.status_code == 403, response.content
    assert set(response.json()) == {"code", "detail"}


@pytest.fixture
def manager(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    client = admin_client()
    assert client.get("/api/demo/identities").status_code == 200
    workspace = Workspace.objects.get(code="DEMO")
    Shop.objects.create(workspace=workspace, code="US-02", display_name="第二店",
                        site="US", timezone="America/Los_Angeles", currency="USD")
    result = post(client, "accounts/admin/grants", revision=1, shop_codes=["US-01", "US-02"])
    assert result.status_code == 200
    return client


def test_545_549_switch_invalidates_old_links_even_for_the_same_shop(manager):
    from workbench.services import publish_notification

    owner = WorkspaceMembership.objects.get(account__user__username=ADMIN_USERNAME)
    event = publish_notification(member=owner, shop=Shop.objects.get(code="US-01"),
                                 event_key="integration:1", kind="saved", record_id="private-record")
    link = f"/api/workbench/notifications/{event.pk}"
    assert manager.get(link).status_code == 200
    assert post(manager, "workbench/scope", shop="US-02").status_code == 200
    denied(manager.get(link))
    result = post(manager, "demo/identity", username=OPERATOR)
    assert result.status_code == 200
    assert result.json()["actor"] == ADMIN_USERNAME
    assert result.json()["username"] == OPERATOR
    board = manager.get("/api/workbench")
    assert board.status_code == 200
    assert board.json()["shop"] == "US-01"
    assert board.json()["notifications"] == []
    assert b"private-record" not in board.content
    denied(manager.get(link))
    denied(manager.post(link + "/read"))
    denied(post(manager, "workbench/scope", shop="US-02"))
    denied(manager.get("/api/grant-options"))
    assert post(manager, "demo/identity", username=ADMIN_USERNAME).status_code == 200
    assert post(manager, "workbench/scope", shop="US-01").status_code == 200
    assert manager.get(link).json()["read"] is False


def test_551_switch_does_not_change_other_sessions_or_survive_logout(manager):
    other = Client()
    assert login(other, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    assert post(other, "workbench/scope", shop="US-02").status_code == 200
    assert post(manager, "demo/identity", username=OPERATOR).status_code == 200
    assert manager.get("/api/workbench").json()["shop"] == "US-01"
    assert other.get("/api/workbench").json()["shop"] == "US-02"
    assert other.get("/api/grant-options").status_code == 200
    assert manager.post("/api/auth/logout").status_code == 200
    assert manager.get("/api/workbench").status_code == 401
    assert login(manager, ADMIN_USERNAME, ADMIN_PASSWORD).status_code == 200
    assert manager.get("/api/session").json()["username"] == ADMIN_USERNAME
    assert manager.get("/api/grant-options").status_code == 200
    assert other.get("/api/workbench").json()["shop"] == "US-02"
