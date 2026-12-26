"""ACC-521：已有本地管理员时再次创建被拒绝，并发创建只产生一个本地管理员。

对应规格：specs/platform/FR-087.yaml ACC-521。
"""

from __future__ import annotations

import threading

import pytest

from platform_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, login_payload, setup_payload


def _admin_count() -> int:
    from accounts.models import AccountProfile

    return AccountProfile.objects.filter(role=AccountProfile.Role.ADMIN).count()


@pytest.mark.django_db
@pytest.mark.parametrize("second_kind", ["demo", "business"])
def test_second_setup_request_is_rejected(client, second_kind):
    """重复创建一律被拒绝，第二次即使换工作区类型也不会建出第二个账号。"""
    first = client.post("/api/setup", data=setup_payload(), content_type="application/json")
    assert first.status_code == 201, first.content

    second = client.post(
        "/api/setup",
        data=setup_payload(username="another-admin", workspace_kind=second_kind),
        content_type="application/json",
    )
    assert second.status_code == 409
    body = second.json()
    assert body["code"] == "admin_exists"
    assert "已存在本地管理员" in body["detail"]

    from workspaces.models import Workspace

    assert Workspace.objects.count() == 1


@pytest.mark.django_db
def test_rejected_setup_keeps_single_admin_and_original_account(client):
    client.post("/api/setup", data=setup_payload(), content_type="application/json")
    client.post(
        "/api/setup",
        data=setup_payload(username="another-admin", workspace_kind="business"),
        content_type="application/json",
    )

    from django.contrib.auth.models import User
    from workspaces.models import Workspace

    assert _admin_count() == 1
    assert Workspace.objects.count() == 1
    assert User.objects.filter(username=ADMIN_USERNAME).count() == 1
    assert not User.objects.filter(username="another-admin").exists()

    # 原账号标识与口令不变
    login = client.post(
        "/api/auth/login", data=login_payload(), content_type="application/json"
    )
    assert login.status_code == 200
    assert login.json()["username"] == ADMIN_USERNAME


@pytest.mark.django_db
def test_setup_status_closes_the_entry_after_admin_exists(client):
    before = client.get("/api/setup/status")
    assert before.status_code == 200
    assert before.json() == {"setup_required": True, "admin_exists": False}

    client.post("/api/setup", data=setup_payload(), content_type="application/json")

    after = client.get("/api/setup/status")
    assert after.status_code == 200
    assert after.json() == {"setup_required": False, "admin_exists": True}


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_setup_requests_create_only_one_admin():
    """两个创建请求同时到达：只产生 1 个本地管理员，第二个被拒绝且不覆盖原账号。"""
    from django.db import connections
    from django.test import Client

    barrier = threading.Barrier(2)
    results: list[tuple[str, int, str]] = []
    failures: list[str] = []

    def worker(username: str, kind: str) -> None:
        try:
            barrier.wait(timeout=15)
            client = Client()
            response = client.post(
                "/api/setup",
                data=setup_payload(username=username, workspace_kind=kind),
                content_type="application/json",
            )
            results.append(
                (username, response.status_code, response.json().get("code", ""))
            )
        except Exception as exc:  # pragma: no cover - 只在异常时记录
            failures.append(repr(exc))
        finally:
            connections.close_all()

    # 两个请求选同一个工作区类型：闸门先落库，唯一约束挡住第二个事务。
    # 异名且不同工作区类型的并发场景见 test_acc521_same_username.py。
    threads = [
        threading.Thread(target=worker, args=("admin-a", "demo")),
        threading.Thread(target=worker, args=("admin-b", "demo")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert not failures, failures
    assert len(results) == 2
    assert sorted(status for _, status, _ in results) == [201, 409]
    rejected = next(item for item in results if item[1] == 409)
    assert rejected[2] == "admin_exists", results

    from django.contrib.auth.models import User

    assert _admin_count() == 1
    assert User.objects.count() == 1

    winner = next(username for username, status, _ in results if status == 201)
    rejected_name = next(username for username, status, _ in results if status == 409)
    assert User.objects.filter(username=winner).exists()
    assert not User.objects.filter(username=rejected_name).exists()

    # 胜出账号可用原口令登录
    client = Client()
    login = client.post(
        "/api/auth/login",
        data=login_payload(username=winner, password=ADMIN_PASSWORD),
        content_type="application/json",
    )
    assert login.status_code == 200
