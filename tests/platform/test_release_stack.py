"""仅用脱敏替身。运行本测试无需 Docker、网络或本机账号。"""
import json
from types import SimpleNamespace

import pytest

import verify_release_stack as probe


@pytest.fixture
def stack(monkeypatch):
    names = ("db", "app", "worker", "collector", "jaeger")
    ids = {s: str(i) * 64 for i, s in enumerate(names, 1)}
    services = {}
    for name in names:
        networks = {"db": ["platform"], "worker": ["platform"], "app": ["platform", "monitoring"]}
        services[name] = dict(service=name, status="running", health="healthy" if name in ("db", "app") else "",
                              ports={}, networks=["demo_" + k for k in networks.get(name, ["monitoring"])],
                              mounts=[], worker=name == "worker")
    for name, internal, external in (("app", "8000", "8001"), ("db", "5432", "5433")):
        services[name]["ports"][internal + "/tcp"] = [{"HostIp": "127.0.0.1", "HostPort": external}]
    services["worker"]["ports"]["8000/tcp"] = None
    services["app"]["mounts"] = [["volume", "demo_backup-data", "/var/lib/platform-backups", True],
                                 ["volume", "demo_trace-data", "/var/lib/platform-traces", True]]
    services["db"]["mounts"] = [["volume", "demo_db-data", "/var/lib/postgresql/data", True]]
    monitor = dict(internal=True, members=[ids[n] for n in ("app", "collector", "jaeger")])
    runtime = dict(app="V1.6/T-931", spec="FR-100/1", migrations=True, backup=True, collector=True, jaeger=True)
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        assert command[0] == "docker" and kwargs["timeout"] > 0
        assert ".Env" not in str(command) and "compose" not in command
        if command[1] == "ps":
            assert "label=com.docker.compose.project=demo" in command and "--all" in command
            result = "\n".join(ids[n] for n in services)
        elif command[1:3] == ["container", "inspect"]:
            result = json.dumps(services[next(n for n in names if ids[n] == command[-1])])
        elif command[1:3] == ["network", "inspect"]:
            assert command[-1] == "demo_monitoring"
            result = json.dumps(monitor)
        else:
            assert command[1] == "exec" and ids["app"] in command
            assert "default_transaction_read_only=on" in str(command)
            assert "MigrationExecutor" in command[-1] and ".migrate(" not in command[-1]
            compile(command[-1], "<probe>", "exec")
            result = json.dumps(runtime)
        return SimpleNamespace(stdout=result, returncode=0)

    monkeypatch.setattr(probe.subprocess, "run", run)
    monkeypatch.setattr(probe, "_health", lambda port: port == 8001)
    return services, monitor, runtime, calls


def test_pass_and_repeat_only_read_commands(stack, capsys):
    for _ in range(2):
        assert probe.main(["--project", "demo", "--port", "8001"]) == 0
    assert "V1.6/T-931" in capsys.readouterr().out
    assert len(stack[3]) == 16


@pytest.mark.parametrize("failure", [
    "missing", "worker", "unhealthy", "no-health", "stopped", "public", "extra", "absent",
    "network", "foreign", "not-private", "read-only", "bind", "wrong-volume", "no-trace",
    "app", "spec", "migrations", "backup", "collector", "jaeger", "api",
])
def test_rejects_incomplete_stack(stack, failure, monkeypatch, capsys):
    services, monitor, runtime, _ = stack
    app = services["app"]
    if failure == "missing":
        del services["db"]
    elif failure == "worker":
        services["worker"]["worker"] = False
    elif failure == "unhealthy":
        app["health"] = "unhealthy"
    elif failure == "no-health":
        services["db"]["health"] = ""
    elif failure == "stopped":
        services["jaeger"]["status"] = "exited"
    elif failure == "public":
        services["db"]["ports"]["5432/tcp"][0]["HostIp"] = "0.0.0.0"
    elif failure == "extra":
        services["collector"]["ports"] = app["ports"]
    elif failure == "absent":
        app["ports"] = {}
    elif failure == "network":
        services["worker"]["networks"].append("demo_monitoring")
    elif failure == "foreign":
        monitor["members"].append("PRIVATE")
    elif failure == "not-private":
        monitor["internal"] = False
    elif failure == "read-only":
        services["db"]["mounts"][0][3] = False
    elif failure == "bind":
        app["mounts"][0][0] = "bind"
    elif failure == "wrong-volume":
        app["mounts"][0][1] = "PRIVATE"
    elif failure == "no-trace":
        app["mounts"].pop()
    elif failure == "api":
        monkeypatch.setattr(probe, "_health", lambda port: False)
    else:
        runtime[failure] = "PRIVATE"
    assert probe.main(["--project", "demo"]) == 1
    output = capsys.readouterr()
    assert output.err and "PRIVATE" not in output.err + output.out


def test_rejects_bad_arguments_and_redacts_errors(stack, monkeypatch, capsys):
    assert probe.main(["--project", "-invalid"]) != 0
    assert probe.main(["--project", "demo", "--port", "PRIVATE"]) != 0
    assert not stack[3]
    assert probe.main(["--project", "demo", "--port", "7777"]) == 1

    def failed(*args, **kwargs):
        raise OSError("PRIVATE")

    monkeypatch.setattr(probe.subprocess, "run", failed)
    assert probe.main(["--project", "demo"]) == 1
    output = capsys.readouterr()
    assert "PRIVATE" not in output.err + output.out


@pytest.mark.parametrize("status,content,ok", [
    (200, b'{"status":"ok","service":"platform"}', True),
    (200, b'{"status":"ok","service":"other"}', False),
    (200, b'{"status":"ok","service":"platform"}' + b' ' * 2000, False),
    (302, b'{"status":"ok","service":"platform"}', False),
    (200, b"PRIVATE", False),
])
def test_health_is_local_bounded_and_does_not_follow_redirects(monkeypatch, status, content, ok):
    from unittest.mock import MagicMock

    factory = MagicMock()
    monkeypatch.setattr(probe, "HTTPConnection", factory)
    response = factory.return_value.getresponse.return_value
    response.status = status
    response.read.side_effect = lambda limit: content[:limit]
    assert probe._health(8765) is ok
    factory.assert_called_once_with("127.0.0.1", 8765, timeout=5)
    factory.return_value.request.assert_called_once_with("GET", "/api/health")
    factory.return_value.close.assert_called_once()
