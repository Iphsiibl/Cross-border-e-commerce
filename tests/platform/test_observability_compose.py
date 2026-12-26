"""ACC-574/576 对外端口、有限重启和采集方向。"""
from pathlib import Path
import errno
from unittest.mock import MagicMock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2] / "deploy" / "compose"
COMPOSE = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))


def test_only_app_can_bridge_to_private_monitoring():
    services = COMPOSE["services"]
    assert COMPOSE["networks"]["monitoring"]["internal"] is True
    for name in ("jaeger", "collector"):
        service = services[name]
        assert not service.get("ports") and not service.get("network_mode")
        assert service["networks"] == ["monitoring"]
        assert ":latest" not in service["image"]
    assert "monitoring" in services["app"]["networks"]
    assert not {"jaeger", "collector"}.intersection(services["app"]["depends_on"])
    assert "monitoring" not in services["db"]["networks"]


def test_collector_crash_has_a_finite_retry_budget():
    collector = COMPOSE["services"]["collector"]
    policy, count = collector["restart"].split(":")
    assert policy == "on-failure" and 0 < int(count)
    config = yaml.safe_load((ROOT / "collector.yaml").read_text(encoding="utf-8"))
    pipeline = config["service"]["pipelines"]["traces"]
    assert pipeline["receivers"] == ["otlp"]
    exporter, = pipeline["exporters"]
    assert config["exporters"][exporter]["endpoint"] == "http://jaeger:4318"
    assert not config["exporters"][exporter]["retry_on_failure"]["enabled"]


def test_jaeger_base_and_query_are_internal_only():
    config = yaml.safe_load((ROOT / "jaeger.yaml").read_text(encoding="utf-8"))
    assert config["extensions"]["jaeger_query"]["base_path"] == "/operations/jaeger"
    assert config["receivers"]["otlp"]["protocols"]["http"]["endpoint"] == "0.0.0.0:4318"


def test_local_trace_log_survives_restart_in_its_own_volume():
    app = COMPOSE["services"]["app"]
    assert app["environment"]["PLATFORM_TRACE_ENABLED"] == "${PLATFORM_TRACE_ENABLED:-1}"
    assert app["environment"]["PLATFORM_TRACE_DIR"] == "/var/lib/platform-traces"
    assert "trace-data:/var/lib/platform-traces" in app["volumes"]
    assert "trace-data" in COMPOSE["volumes"]
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY apps/platform/observability/" in dockerfile
    assert "/var/lib/platform-traces" in dockerfile


def test_timeout_is_not_proof_of_jaeger_refusal(monkeypatch):
    import verify_trace_stack as smoke

    sock = MagicMock()
    monkeypatch.setattr(smoke.socket, "socket", lambda: sock)
    result = sock.__enter__.return_value.connect_ex
    for value in (0, errno.ETIMEDOUT):
        result.return_value = value
        with pytest.raises(RuntimeError):
            smoke.check_refusal()
    result.return_value = errno.ECONNREFUSED
    smoke.check_refusal()


def test_jaeger_preload_does_not_resolve_under_trace_route():
    from observability.jaeger import _asset_urls

    page = b'<link href="./static/ui.css"><script src="./static/bundle.js"></script>'
    expected = b'<link href="/operations/jaeger/static/ui.css"><script src="/operations/jaeger/static/bundle.js"></script>'
    assert _asset_urls(page) == expected
    assert _asset_urls(expected) == expected
