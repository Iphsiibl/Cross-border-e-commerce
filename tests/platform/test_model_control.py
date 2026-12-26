"""真实模型控制面只用合成凭据和本地 HTTP 替身。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from django.db import connections
from django.test import Client

from observability import deepseek
from platform_helpers import ADMIN_PASSWORD
from platform_scenarios import create_account, login
from test_operations import admin
from test_deepseek_connection import lab

URL = "/api/operations/model"
pytestmark = pytest.mark.django_db


def post(client, action, revision, **extra):
    return client.post(URL, dict(action=action, revision=revision, **extra), content_type="application/json")


def test_admin_csrf_and_scope(admin, lab):
    assert create_account(admin, username="finance", password=ADMIN_PASSWORD, workspace_code="DEMO",
                          shop_code="US-01", role="finance").status_code == 201
    finance = Client()
    assert login(finance, "finance", ADMIN_PASSWORD).status_code == 200
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = admin.cookies.copy()
    assert post(strict, "enable", 0).status_code == 403
    assert admin.post("/api/demo/identity", {"username": "demo-operator"},
                      content_type="application/json").status_code == 200
    for client in (finance, Client(), admin):
        assert client.get(URL).status_code == post(client, "enable", 0).status_code == 403
    lab[0].assert_not_called()


def test_default_off_and_only_explicit_sample(admin, lab):
    before = admin.get(URL)
    assert before.status_code == 200 and before["Cache-Control"] == "no-store"
    assert before.json() == dict(available=True, enabled=False, busy=False, revision=0, last=None)
    assert post(admin, "test", 0, confirm=True).status_code == 409
    assert admin.get(URL + "?action=enable").status_code == 400
    assert admin.generic("GET", URL, b"{}").status_code == 400
    assert admin.put(URL).status_code == 405
    assert post(admin, "enable", False).status_code == 400
    assert post(admin, "enable", 0).json()["enabled"] is True
    assert admin.get(URL).json()["enabled"] is True
    for extra in ({}, {"confirm": 1}, {"confirm": False}, {"confirm": True, "prompt": "private"}):
        assert post(admin, "test", 1, **extra).status_code == 400
    lab[0].assert_not_called()
    result = post(admin, "test", 1, confirm=True).json()
    last = result["last"]
    assert last == dict(passed=True, elapsed_ms=last["elapsed_ms"], input_tokens=70,
                        output_tokens=12, max_cost_micro_cny=236)
    assert last["elapsed_ms"] >= 0 and result["revision"] == 2 and result["busy"] is False
    assert post(admin, "test", 1, confirm=True).status_code == 409
    assert post(admin, "disable", 2).json()["enabled"] is False
    assert post(admin, "test", 3, confirm=True).status_code == 409
    assert admin.get(URL).json()["last"] == last
    assert lab[0].call_count == 1


def test_missing_config_can_still_disable(admin, lab):
    assert post(admin, "enable", 0).status_code == 200
    deepseek.SECRET.unlink()
    assert admin.get(URL).json()["available"] is False
    assert post(admin, "test", 1, confirm=True).status_code == 409
    assert post(admin, "disable", 1).json()["enabled"] is False
    assert post(admin, "enable", 2).status_code == 409
    lab[0].assert_not_called()


def test_disable_from_same_tab_after_request_reservation(admin, lab):
    assert post(admin, "enable", 0).status_code == 200
    assert post(admin, "test", 1, confirm=True).status_code == 200
    assert post(admin, "disable", 1).json()["enabled"] is False
    assert post(admin, "enable", 3).status_code == 200
    assert post(admin, "disable", 3).status_code == 409
    assert post(admin, "disable", 1).status_code == 409


def test_timeout_redacted_and_reserved(admin, lab):
    lab[1].request.side_effect = TimeoutError("private-raw")
    assert post(admin, "enable", 0).status_code == 200
    result = post(admin, "test", 1, confirm=True)
    assert result.status_code == 200 and result.json()["last"]["passed"] is False
    assert b"private" not in result.content and b"synthetic-credential" not in result.content
    assert post(admin, "test", 1, confirm=True).status_code == 409
    assert lab[0].call_count == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_confirm_one_call_disable_while_in_flight(admin, lab):
    assert post(admin, "enable", 0).status_code == 200
    gate, started, finish = Barrier(2), Event(), Event()

    def hold(*args, **kwargs):
        started.set()
        assert finish.wait(15)

    def send(_):
        client = Client()
        client.cookies = admin.cookies.copy()
        try:
            gate.wait(10)
            return post(client, "test", 1, confirm=True).status_code
        finally:
            connections.close_all()

    lab[1].request.side_effect = hold
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(send, i) for i in range(2)]
        try:
            assert started.wait(10)
            assert admin.get(URL).json()["busy"] is True
            assert post(admin, "test", 2, confirm=True).status_code == 409
            assert post(admin, "disable", 2).json()["enabled"] is False
        finally:
            finish.set()
        assert sorted(f.result() for f in futures) == [200, 409]
    state = admin.get(URL).json()
    assert state["last"]["passed"] and not state["enabled"] and not state["busy"]
    assert lab[0].call_count == 1
