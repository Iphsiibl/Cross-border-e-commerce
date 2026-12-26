"""已安装 Windows 平台的启停契约。默认不访问 Docker、浏览器或真实配置。"""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import subprocess
from threading import Event

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("platform_control", ROOT / "deploy/compose/platform_control.py")
ctl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ctl)

SERVICES = ("app", "db", "worker", "collector", "jaeger")


@pytest.fixture
def lab(tmp_path, monkeypatch):
    config = tmp_path / "local config" / "wolin-live.env"
    config.parent.mkdir()
    config.write_text("private-test-value")
    calls, opened = [], []
    state = dict(online=True, running=False, port="127.0.0.1:8002", services=SERVICES)
    prefix = ("compose", "--env-file", str(config), "-p", "wolin-live", "-f",
              str(ROOT / "deploy/compose/compose.yaml"))

    def docker(*args, timeout=30):
        calls.append(args)
        if args[0] == "info":
            if not state["online"]:
                raise subprocess.CalledProcessError(1, args)
        elif args[:2] == ("desktop", "start"):
            state["online"] = True
        else:
            assert args[:len(prefix)] == prefix
            cmd = args[len(prefix):]
            if cmd[0] == "ps":
                value = "running" if state["running"] else "exited"
                return "\n".join(f"{s} {value}" for s in state["services"])
            if cmd[0] == "start":
                assert "--wait" in cmd
                state["running"] = True
            elif cmd[0] == "stop":
                if not state.get("stuck"):
                    state["running"] = False
            elif cmd == ("port", "app", "8000"):
                return state["port"]
            else:
                pytest.fail(str(cmd))
        return ""

    pages = {
        "/api/health": json.dumps({"status": "ok", "service": "platform"}).encode(),
        "/": b'<div id="app"></div><script src="/static/assets/index-345.js"></script>',
        "/static/assets/index-345.js": b"void 0;",
    }
    monkeypatch.setattr(ctl, "docker", docker)
    monkeypatch.setattr(ctl, "read_local", pages.get)
    monkeypatch.setattr(ctl, "open_page", opened.append)
    return config, calls, state, opened, pages


def test_cold_start_repeat_and_graceful_stop(lab):
    cfg, calls, state, opened, pages = lab
    state["online"] = False
    ctl.control("start", cfg)
    ctl.control("start", cfg, browser=False)
    assert state["running"] and opened == ["http://127.0.0.1:8002/"]
    assert sum(cmd[:2] == ("desktop", "start") for cmd in calls) == 1
    ctl.control("stop", cfg)
    ctl.control("stop", cfg)
    assert not state["running"] and sum("stop" in cmd for cmd in calls) == 1
    assert cfg.read_text() == "private-test-value"


@pytest.mark.parametrize("case", ["missing", "wrong-port", "no-worker", "unexpected", "health", "html", "asset"])
def test_never_open_unknown_or_incomplete_instance(lab, case):
    cfg, calls, state, opened, pages = lab
    if case == "missing":
        cfg = cfg.with_name("absent.env")
    elif case == "wrong-port":
        state["port"] = "0.0.0.0:8002"
    elif case == "no-worker":
        state["services"] = ("app", "db")
    elif case == "unexpected":
        state["services"] += ("other",)
    else:
        pages[{"health": "/api/health", "html": "/", "asset": "/static/assets/index-345.js"}[case]] = b""
    with pytest.raises(ctl.ControlError):
        ctl.control("start", cfg)
    assert not opened
    if case in {"missing", "no-worker", "unexpected"}:
        assert not any("start" in cmd for cmd in calls)


def test_stop_rechecks_and_never_starts_desktop(lab):
    cfg, calls, state, *_ = lab
    state.update(running=True, stuck=True)
    with pytest.raises(ctl.ControlError):
        ctl.control("stop", cfg)
    state["online"] = False
    with pytest.raises(ctl.ControlError):
        ctl.control("stop", cfg)
    assert not any("start" in cmd for cmd in calls)


def test_simultaneous_clicks_cannot_interrupt_start(lab, monkeypatch):
    cfg, calls, state, opened, pages = lab
    reached, finish = Event(), Event()

    def read(path):
        reached.set()
        assert finish.wait(10)
        return pages[path]

    monkeypatch.setattr(ctl, "read_local", read)
    with ThreadPoolExecutor(2) as pool:
        start = pool.submit(ctl.control, "start", cfg)
        try:
            assert reached.wait(10)
            with pytest.raises(ctl.ControlError, match="正在"):
                pool.submit(ctl.control, "stop", cfg).result(timeout=5)
        finally:
            finish.set()
        start.result()
    assert state["running"] and not any("stop" in cmd for cmd in calls)
