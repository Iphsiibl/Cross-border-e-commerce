"""真实服务验收脚本的可测助手。

复核反例一：脚本在冷启动后没有等健康就绪就断言并发创建的候选，
会把「未就绪」误判成通过或失败。
复核反例二：脚本缺少真实并发登录的断言。

这两个助手先写成失败断言，再在脚本里实现。
"""

from __future__ import annotations

import json

import pytest

import verify_running_stack as stack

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


@pytest.mark.parametrize("ready", [False, True])
def test_main_stops_before_setup_without_health_or_csrf(monkeypatch, ready):
    paths = []

    def call(self, path, **kwargs):
        paths.append(path)
        assert path in ("/api/health", "/")
        return (200 if ready else 503), "", {}

    monkeypatch.setattr(stack.Client, "call", call)
    monkeypatch.setattr(stack.time, "sleep", lambda _: None)
    assert stack.main(["--password", "Synthetic-2026", "--health-attempts", "1"]) == 2
    assert paths == (["/api/health", "/"] if ready else ["/api/health"])


@pytest.mark.parametrize("accept_loser", [False, True])
def test_main_checks_both_passwords(monkeypatch, accept_loser):
    paths = []
    candidates = []
    logins = []
    identity = dict(username="e2e-admin", role="admin", role_label="管理员", source="演示",
                    workspace={"kind": "demo", "kind_label": "演示", "code": "DEMO"},
                    shop={"code": "US-01", "site": "US", "currency": "USD",
                          "timezone": "America/Los_Angeles"})

    def call(self, path, *, payload=None, headers=None, **kwargs):
        paths.append(path)
        if path == "/api/health" and paths.count(path) == 1:
            raise ConnectionRefusedError
        if path == "/api/setup":
            if payload["workspace_kind"] == "business":
                return 400, '{"code":"workspace_not_configured"}', {}
            if payload["username"] == identity["username"] and len(candidates) < 2:
                candidates.append(payload["password"])
                if len(candidates) == 1:
                    return 201, json.dumps(identity), {}
            return 409, '{"code":"admin_exists","detail":"已存在本地管理员"}', {}
        if path == "/api/auth/login":
            if payload["username"] == identity["username"]:
                logins.append(payload["password"])
                if payload["password"] in (candidates if accept_loser else candidates[:1]):
                    self.active = True
                    return 200, json.dumps(identity), {}
            return 401, '{"code":"invalid_credentials"}', {}
        if path == "/api/session":
            if getattr(self, "active", False):
                return 200, json.dumps(identity), {}
            return 401, "{}", {}
        if path == "/api/auth/logout":
            self.active = False
        return 200, "{}", {}

    monkeypatch.setattr(stack.Client, "call", call)
    monkeypatch.setattr(stack.Client, "cookie", lambda self, name: "test" if
                        name == "platform_csrftoken" or getattr(self, "active", False) else "")
    monkeypatch.setattr(stack.time, "sleep", lambda _: None)
    code = stack.main(["--password", "Synthetic-2026"])
    assert len(set(candidates)) == 2
    assert set(candidates) <= set(logins)
    assert paths[:3] == ["/api/health", "/api/health", "/"]
    assert code == int(accept_loser)


@pytest.mark.parametrize("mode,changed", [
    ("mismatch", None), ("empty", None),
    *((mode, field) for mode in ("business", "repeat") for field in
      (None, "username", "role", "workspace.code", "shop.code", "shop.currency", "source", "html",
       "stale_active", "missing_prompt")),
])
def test_main_workspace_and_skip_setup(monkeypatch, mode, changed):
    business = mode in ("business", "mismatch")
    paths = []
    args = ["--password", "Synthetic-2026"]
    restarted = False
    replays = []

    def restart(*args, **kwargs):
        nonlocal restarted
        restarted = True
        return stack.subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(stack.subprocess, "run", restart)
    args.extend(["--restart-command", "mock-restart"])
    if not business:
        args.append("--skip-setup")
    values = dict(WORKSPACE_CODE="B01", WORKSPACE_NAME="Synthetic", SHOP_CODE="GB-01",
                  SITE="GB", TIMEZONE="Europe/London", CURRENCY="GBP", SOURCE_LABEL="fixture")
    for key, value in values.items():
        if business:
            monkeypatch.setenv("PLATFORM_BUSINESS_" + key, value)
        else:
            monkeypatch.delenv("PLATFORM_BUSINESS_" + key, raising=False)
    identity = dict(
        username="e2e-admin-biz" if business else "e2e-admin", role="admin", role_label="管理员",
        workspace=dict(kind="business", kind_label="业务", code="B01", display_name="Synthetic")
        if business else dict(kind="demo", kind_label="演示", code="DEMO"),
        shop=dict(code="GB-01", site="GB", timezone="Europe/London",
                  currency="EUR" if mode == "mismatch" else "GBP")
        if business else dict(code="US-01", site="US", currency="USD", timezone="America/Los_Angeles"),
        source="fixture" if business else "演示",
    )

    def call(self, path, *, payload=None, **kwargs):
        paths.append(path)
        if path == "/api/setup/status":
            return 200, json.dumps({"setup_required": mode != "repeat", "admin_exists": mode == "repeat"}), {}
        if path == "/api/setup":
            if business and payload["workspace_kind"] == "business":
                return 201, json.dumps(identity), {}
            return 409, '{"code":"admin_exists"}', {}
        if path == "/api/auth/login":
            if payload == dict(username=identity["username"], password=args[1]):
                self.active = True
                if restarted and changed and changed not in {"stale_active", "missing_prompt"}:
                    if changed == "html":
                        return 200, "<html>unavailable</html>", {}
                    altered = json.loads(json.dumps(identity))
                    parent, _, key = changed.rpartition(".")
                    target = altered[parent] if parent else altered
                    target[key] = "EUR" if key == "currency" else "different"
                    return 200, json.dumps(altered), {}
                return 200, json.dumps(identity), {}
            return 401, "{}", {}
        if path == "/api/session":
            if getattr(self, "active", False):
                return 200, json.dumps(identity), {}
            if restarted:
                replays.append(path)
            if len(replays) == 2 and changed == "stale_active":
                return 200, json.dumps(identity), {}
            if changed == "missing_prompt":
                return 401, "{}", {}
            return 401, json.dumps({"code": "authentication_required", "detail": "请先登录后再访问受保护入口。"}), {}
        if path == "/api/auth/logout":
            self.active = False
        return 200, "{}", {}

    monkeypatch.setattr(stack.Client, "call", call)
    monkeypatch.setattr(stack.Client, "cookie", lambda self, name: "test")
    code = stack.main(args)
    if not business:
        assert "/api/setup" not in paths
    if mode == "empty":
        assert "/api/auth/login" not in paths
        assert code != 0
    elif mode == "mismatch" or changed:
        assert restarted
        assert code == 1
    else:
        assert restarted
        assert "/api/auth/logout" in paths
        assert code == 0
