"""ACC-521 返工：同名重复创建与同名并发创建。

复核反例：同名重复创建曾返回 400 invalid_input（只说明重名），
而不是明确的「已存在本地管理员」。本文件固定正确行为：

- 先判定是否已有本地管理员，已有则一律 409 admin_exists，并说明已有管理员。
- 第二个请求即使换成别的账号标识，也不得建出第二个管理员。
- 两个同名创建请求同时到达时，只产生一个本地管理员，被拒的那个明确说明已有管理员。
- 原账号标识与口令不变。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.auth.models import User
from django.test import Client, override_settings

from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, login_payload, setup_payload


def _admin_count() -> int:
    from accounts.models import AccountProfile

    return AccountProfile.objects.filter(role=AccountProfile.Role.ADMIN).count()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("pause", ["before", "after"])
def test_same_name_commit_during_validation(monkeypatch, pause):
    from django.db import connections

    from accounts import services
    from accounts.models import SetupState
    from workspaces.models import Shop, Workspace

    paused = threading.Event()
    resume = threading.Event()
    validate = services._validate_username
    loser = "Synthetic-Second-2026"

    def controlled_validate(username):
        if paused.is_set():
            return validate(username)
        if pause == "after":
            validate(username)
        paused.set()
        assert resume.wait(20)
        if pause == "before":
            validate(username)

    def create(password):
        try:
            return Client().post("/api/setup", setup_payload(password=password),
                                 content_type="application/json")
        finally:
            connections.close_all()

    monkeypatch.setattr(services, "_validate_username", controlled_validate)
    with ThreadPoolExecutor(max_workers=2) as pool:
        slow = pool.submit(create, loser)
        try:
            assert paused.wait(10)
            assert pool.submit(create, ADMIN_PASSWORD).result(timeout=15).status_code == 201
            digest = User.objects.get().password
        finally:
            resume.set()
        rejected = slow.result(timeout=15)

    assert rejected.status_code == 409
    assert rejected.json()["code"] == "admin_exists"
    assert "已存在本地管理员" in rejected.json()["detail"]
    assert _admin_count() == 1
    for model in (User, SetupState, Workspace, Shop):
        assert model.objects.count() == 1
    assert User.objects.get(username=ADMIN_USERNAME).password == digest
    for password, status in [(ADMIN_PASSWORD, 200), (loser, 401)]:
        response = Client().post("/api/auth/login", login_payload(password=password),
                                 content_type="application/json")
        assert response.status_code == status


@pytest.mark.django_db
def test_duplicate_setup_with_same_username_is_rejected_as_admin_exists(client):
    """同名重复创建：明确说明已存在本地管理员，而不是只说重名。"""
    first = client.post("/api/setup", data=setup_payload(), content_type="application/json")
    assert first.status_code == 201, first.content

    digest_before = User.objects.get(username=ADMIN_USERNAME).password

    second = client.post("/api/setup", data=setup_payload(), content_type="application/json")
    assert second.status_code == 409, second.content
    body = second.json()
    assert body["code"] == "admin_exists"
    assert "已存在本地管理员" in body["detail"]

    # 原账号标识与口令不变
    assert User.objects.filter(username=ADMIN_USERNAME).count() == 1
    assert User.objects.get(username=ADMIN_USERNAME).password == digest_before
    assert _admin_count() == 1
    login = client.post(
        "/api/auth/login", data=login_payload(), content_type="application/json"
    )
    assert login.status_code == 200
    assert login.json()["username"] == ADMIN_USERNAME


@pytest.mark.django_db
def test_duplicate_setup_with_same_username_does_not_change_workspace(client):
    from workspaces.models import Shop, Workspace

    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post("/api/setup", data=setup_payload(), content_type="application/json")

    assert Workspace.objects.count() == 1
    assert Shop.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_setup_with_same_username_creates_one_admin():
    """两个同名创建请求同时到达：只产生一个管理员，被拒的明确说明已有管理员。"""
    barrier = threading.Barrier(2)
    results: list[tuple[int, str]] = []
    failures: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        from django.db import connections

        try:
            barrier.wait(timeout=15)
            client = Client()
            response = client.post(
                "/api/setup",
                data=setup_payload(),
                content_type="application/json",
            )
            payload = response.json()
            with lock:
                results.append((response.status_code, payload.get("code", "")))
        except Exception as exc:  # pragma: no cover - 只在异常时记录
            failures.append(repr(exc))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert not failures, failures
    assert len(results) == 2
    assert sorted(status for status, _ in results) == [201, 409]
    rejected = next(item for item in results if item[0] == 409)
    assert rejected[1] == "admin_exists", results

    assert _admin_count() == 1
    assert User.objects.filter(username=ADMIN_USERNAME).count() == 1

    # 胜出的账号可用原口令登录
    client = Client()
    login = client.post(
        "/api/auth/login", data=login_payload(), content_type="application/json"
    )
    assert login.status_code == 200


@pytest.mark.django_db(transaction=True)
def test_concurrent_setup_with_different_usernames_keeps_one_admin_and_one_password():
    """异名并发创建：被拒的请求不得建出第二个管理员，原账号口令不变。

    两个请求分别选演示与业务工作区，工作区编号互不相同，
    因此只有数据库唯一闸门能挡住第二个管理员。
    """
    from test_business_workspace_config import BUSINESS_TEMPLATE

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
    barrier = threading.Barrier(2)
    results: list[tuple[int, str, str]] = []
    failures: list[str] = []
    lock = threading.Lock()

    def worker(username: str, kind: str) -> None:
        from django.db import connections

        try:
            barrier.wait(timeout=15)
            client = Client()
            response = client.post(
                "/api/setup",
                data=setup_payload(username=username, workspace_kind=kind),
                content_type="application/json",
            )
            payload = response.json()
            with lock:
                results.append((response.status_code, payload.get("code", ""), username))
        except Exception as exc:  # pragma: no cover - 只在异常时记录
            failures.append(repr(exc))
        finally:
            connections.close_all()

    with override_settings(PLATFORM_WORKSPACE_TEMPLATES=templates):
        threads = [
            threading.Thread(target=worker, args=("admin-a", "demo")),
            threading.Thread(target=worker, args=("admin-b", "business")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

    assert not failures, failures
    assert len(results) == 2
    assert sorted(status for status, _, _ in results) == [201, 409]
    rejected = next(item for item in results if item[0] == 409)
    assert rejected[1] == "admin_exists"
    assert _admin_count() == 1
    assert User.objects.count() == 1
