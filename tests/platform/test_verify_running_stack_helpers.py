"""真实服务验收脚本的可测助手。

复核反例一：脚本在冷启动后没有等健康就绪就断言并发创建的候选，
会把「未就绪」误判成通过或失败。
复核反例二：脚本缺少真实并发登录的断言。

这两个助手先写成失败断言，再在脚本里实现。
"""

from __future__ import annotations

import pytest

from verify_running_stack import identity_signature, wait_for_health


class _FakeClient:
    """记录调用次数，按脚本给定的结果序列返回。"""

    def __init__(self, statuses: list[int]) -> None:
        self.statuses = list(statuses)
        self.calls = 0

    def call(self, path: str, **kwargs):
        self.calls += 1
        status = self.statuses.pop(0) if self.statuses else 599
        return status, "", {}


def test_wait_for_health_returns_true_once_service_is_ready():
    client = _FakeClient([503, 503, 200])
    assert wait_for_health(client, attempts=5, delay=0) is True
    assert client.calls == 3


def test_wait_for_health_returns_false_when_service_never_becomes_ready():
    client = _FakeClient([503, 503])
    assert wait_for_health(client, attempts=2, delay=0) is False
    assert client.calls == 2


def test_wait_for_health_does_not_treat_error_as_ready():
    client = _FakeClient([500, 500, 500])
    assert wait_for_health(client, attempts=3, delay=0) is False


def test_identity_signature_covers_identity_workspace_shop_and_source():
    payload = {
        "username": "e2e-admin",
        "role": "admin",
        "role_label": "管理员",
        "workspace": {"code": "DEMO", "kind": "demo", "kind_label": "演示"},
        "shop": {"code": "US-01", "site": "US", "currency": "USD"},
        "source": "演示",
    }
    assert identity_signature(payload) == (
        "e2e-admin",
        "admin",
        "DEMO",
        "US-01",
        "演示",
    )


def test_identity_signature_distinguishes_different_identities():
    first = {
        "username": "a",
        "role": "admin",
        "workspace": {"code": "DEMO"},
        "shop": {"code": "US-01"},
        "source": "演示",
    }
    second = {
        "username": "b",
        "role": "admin",
        "workspace": {"code": "DEMO"},
        "shop": {"code": "US-01"},
        "source": "演示",
    }
    assert identity_signature(first) != identity_signature(second)


def test_identity_signature_tolerates_missing_optional_fields():
    payload = {"username": "a", "workspace": {}, "shop": {}}
    signature = identity_signature(payload)
    assert signature[0] == "a"
    assert None in signature
