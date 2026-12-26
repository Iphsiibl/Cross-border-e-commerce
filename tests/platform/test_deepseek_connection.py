"""DeepSeek 联调与配置隔离。仅使用合成令牌和本地替身。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock
import json
from pathlib import Path

import pytest
import yaml

from observability import deepseek as api
from test_operations import admin


@pytest.fixture
def lab(monkeypatch, tmp_path):
    key = tmp_path / "secret"
    key.write_text("synthetic-credential")
    monkeypatch.setattr(api, "SECRET", key)
    monkeypatch.setenv("PLATFORM_TRACE_DIR", str(tmp_path))
    monkeypatch.setenv("DEEPSEEK_API_BASE", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_MODEL", "deepseek-flash")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    connection = Mock()
    factory = Mock(return_value=connection)
    monkeypatch.setattr(api, "HTTPSConnection", factory)
    reply = connection.getresponse.return_value
    reply.status = 200
    reply.read.return_value = json.dumps({
        "choices": [{"finish_reason": "stop", "message": {"content":
            '{"tools":["settlements","orders","rates"]}'}}],
        "usage": {"prompt_tokens": 70, "completion_tokens": 12},
    }).encode()
    return factory, connection, reply


def test_no_request_on_configuration_or_missing_secret(lab, monkeypatch):
    factory, _, _ = lab
    assert api.status() == "configured"
    api.SECRET.unlink()
    assert api.status() is None
    assert api.verify_sample() is None
    factory.assert_not_called()


@pytest.mark.parametrize("name,value", [("DEEPSEEK_API_BASE", "https://api.deepseek.com.example"),
                                        ("LLM_MODEL", "other"), ("LLM_MODEL", "secret\nvalue")])
def test_disallow_redirected_credentials_and_unknown_tariffs(lab, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert api.status() == "unavailable"
    assert api.verify_sample() is None
    lab[0].assert_not_called()


def test_only_one_concurrent_sample_with_bounded_payload(lab):
    factory, conn, _ = lab
    gate = Barrier(5)

    def run(_):
        gate.wait(timeout=10)
        return api.verify_sample()

    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(run, range(5)))
    assert len([r for r in results if r]) == 1
    assert api.status() == "verified"
    assert api.verify_sample() is None
    assert factory.call_count == conn.request.call_count == 1
    assert factory.call_args.args == ("api.deepseek.com",)
    assert factory.call_args.kwargs["timeout"] <= 15
    assert conn.request.call_args.args == ("POST", "/chat/completions")
    kwargs = conn.request.call_args.kwargs
    assert kwargs["headers"]["Authorization"] == "Bearer synthetic-credential"
    body = json.loads(kwargs["body"])
    assert body["model"] == "deepseek-flash" and body["max_tokens"] <= 64
    assert body["thinking"] == {"type": "disabled"}
    assert "tools" not in body and len(kwargs["body"]) < 1024
    assert b"synthetic-credential" not in kwargs["body"]
    assert all(b"synthetic-credential" not in f.read_bytes()
               for f in api.SECRET.parent.iterdir() if f != api.SECRET)
    conn.close.assert_called_once()


@pytest.mark.parametrize("scenario", ["redirect", "timeout", "invalid", "injection"])
def test_no_retry_and_no_raw_provider_output(lab, scenario, capsys, caplog):
    factory, conn, reply = lab
    if scenario == "redirect":
        reply.status = 307
    elif scenario == "timeout":
        conn.request.side_effect = TimeoutError("synthetic-credential")
    elif scenario == "injection":
        reply.read.return_value = reply.read.return_value.replace(b"orders", b"close")
    else:
        reply.read.return_value = b"synthetic-credential"
    assert api.verify_sample() is None and api.status() == "unavailable"
    assert api.verify_sample() is None and factory.call_count == 1
    assert "synthetic-credential" not in str(capsys.readouterr()) + caplog.text


@pytest.mark.django_db
def test_readonly_summary_redacts_and_never_calls_api(admin, lab):
    response = admin.get("/api/operations/summary")
    assert response.json()["model"]["deepseek"] == "configured"
    assert b"synthetic-credential" not in response.content
    lab[0].assert_not_called()


def test_explicit_app_only_override():
    overlay = yaml.safe_load((Path(__file__).resolve().parents[2] /
        "deploy/compose/deepseek.yaml").read_text(encoding="utf-8"))
    assert set(overlay["services"]) == {"app"}
    app = overlay["services"]["app"]
    assert "DEEPSEEK_API_KEY" not in app["environment"] and "env_file" not in app
    assert overlay["secrets"]["deepseek_api_key"]["environment"] == "DEEPSEEK_API_KEY"
    assert app["secrets"] == ["deepseek_api_key"]
