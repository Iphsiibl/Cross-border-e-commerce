"""ACC-534：并发读取互不交叉，并发创建各只产生一条记录。

对应 FR-088 的 ACC-534 与口径 Q-248：

- 两个工作区的查看者账号同时请求同一受保护资源路径时，各自只得到本工作区的结果，
  任何一方都不返回另一工作区的内容与汇总数。
- 两个并发创建业务工作区的请求只产生 1 个工作区与 1 个稳定编号，第 2 个请求被拒绝
  且不覆盖原记录，返回 HTTP 409 并给出可读原因。
- 两个并发创建同一账号标识的请求只产生 1 个账号，不产生重复账号，第 2 个请求同样
  返回 HTTP 409。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.test import Client, override_settings

from platform_scenarios import (
    BUSINESS_SHOP_CODE,
    BUSINESS_WORKSPACE_CODE,
    DEMO_SHOP_CODE,
    DEMO_WORKSPACE_CODE,
    WORKSPACE_TEMPLATES,
    admin_client,
    create_account,
    create_workspace,
    login,
    two_workspaces,
)


@pytest.mark.django_db(transaction=True)
def test_two_viewers_reading_the_same_path_do_not_cross(two_workspaces):
    """两个工作区的查看者并发请求同一路径，各自只得到本工作区的结果。"""
    barrier = threading.Barrier(2)
    results: list[tuple[str, int, list[str], int]] = []
    failures: list[str] = []
    lock = threading.Lock()

    def worker(name: str, password: str, expected_shop: str) -> None:
        from django.db import connections

        try:
            client = Client()
            assert login(client, name, password).status_code == 200
            barrier.wait(timeout=15)
            response = client.get("/api/shops")
            body = response.json()
            with lock:
                results.append(
                    (
                        name,
                        response.status_code,
                        [item["code"] for item in body.get("items", [])],
                        body.get("total", -1),
                    )
                )
        except Exception as exc:  # pragma: no cover - 只在异常时记录
            failures.append(repr(exc))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(worker, two_workspaces.demo_viewer, two_workspaces.demo_viewer_password, DEMO_SHOP_CODE),
            pool.submit(
                worker,
                two_workspaces.business_viewer,
                two_workspaces.business_viewer_password,
                BUSINESS_SHOP_CODE,
            ),
        ]
        for future in futures:
            future.result(timeout=60)

    assert not failures, failures
    assert len(results) == 2
    by_user = {name: (status, codes, total) for name, status, codes, total in results}
    demo_status, demo_codes, demo_total = by_user[two_workspaces.demo_viewer]
    business_status, business_codes, business_total = by_user[two_workspaces.business_viewer]

    assert demo_status == 200 and business_status == 200
    assert demo_codes == [DEMO_SHOP_CODE]
    assert business_codes == [BUSINESS_SHOP_CODE]
    assert demo_total == 1 and business_total == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_business_workspace_creation_keeps_one_workspace():
    """两个并发创建业务工作区的请求只产生 1 个工作区与 1 个稳定编号，第 2 个返回 409。"""
    from workspaces.models import Shop, Workspace

    barrier = threading.Barrier(2)
    results: list[tuple[int, str]] = []
    failures: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        from django.db import connections

        try:
            client = Client()
            assert login(client, "admin", "Admin-Local-2026").status_code == 200
            barrier.wait(timeout=15)
            response = create_workspace(client, "business")
            payload = response.json()
            with lock:
                results.append((response.status_code, payload.get("code", "")))
        except Exception as exc:  # pragma: no cover - 只在异常时记录
            failures.append(repr(exc))
        finally:
            connections.close_all()

    with override_settings(PLATFORM_WORKSPACE_TEMPLATES=dict(WORKSPACE_TEMPLATES)):
        admin_client()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker) for _ in range(2)]
            for future in futures:
                future.result(timeout=60)

    assert not failures, failures
    assert len(results) == 2
    statuses = sorted(status for status, _ in results)
    assert statuses == [201, 409], results
    rejected = next(item for item in results if item[0] == 409)
    assert rejected[1] == "workspace_exists", results

    assert Workspace.objects.filter(kind="business").count() == 1
    assert Workspace.objects.filter(kind="business").values_list("code", flat=True).distinct().count() == 1
    assert Shop.objects.filter(workspace__kind="business").count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_account_creation_with_same_username_keeps_one_account():
    """两个并发创建同一账号标识的请求只产生 1 个账号，第 2 个返回 409。"""
    from accounts.models import AccountProfile

    with override_settings(PLATFORM_WORKSPACE_TEMPLATES=dict(WORKSPACE_TEMPLATES)):
        client = admin_client()
        barrier = threading.Barrier(2)
        results: list[tuple[int, str]] = []
        failures: list[str] = []
        lock = threading.Lock()

        def worker() -> None:
            from django.db import connections

            try:
                barrier.wait(timeout=15)
                worker_client = Client()
                assert (
                    login(worker_client, "admin", "Admin-Local-2026").status_code == 200
                )
                response = create_account(
                    worker_client,
                    username="t602-race-viewer",
                    password="Sorrel-3308-Synthetic",
                    workspace_code=DEMO_WORKSPACE_CODE,
                    shop_code=DEMO_SHOP_CODE,
                )
                payload = response.json()
                with lock:
                    results.append((response.status_code, payload.get("code", "")))
            except Exception as exc:  # pragma: no cover - 只在异常时记录
                failures.append(repr(exc))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker) for _ in range(2)]
            for future in futures:
                future.result(timeout=60)

    assert not failures, failures
    assert len(results) == 2
    statuses = sorted(status for status, _ in results)
    assert statuses == [201, 409], results
    rejected = next(item for item in results if item[0] == 409)
    assert rejected[1] == "account_exists", results

    assert AccountProfile.objects.filter(user__username="t602-race-viewer").count() == 1
    assert BUSINESS_WORKSPACE_CODE and BUSINESS_SHOP_CODE
