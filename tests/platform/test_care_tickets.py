"""T-931 演示工单。真实领域事务由外层负责，此处串行化写入并模拟重启恢复。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier, Lock
import json

import pytest

from care import tickets


SERVICE = dict(shop="US-01", demo=True, actor="a", username="agent", roles=["service"],
               authorized={"agent": ["service"], "peer": ["service"], "safety": ["safety"]},
               orders=[dict(order="O2", sku="B-01", source="合成样例 A")],
               time="2026-12-26T00:00:00+00:00")
SAFETY = dict(SERVICE, actor="s", username="safety", roles=["safety"])
ADMIN = dict(SERVICE, actor="c", username="admin", roles=["care_admin"])


@pytest.fixture(autouse=True)
def stub(monkeypatch):
    class Replay:
        valid = True
        calls = 0

        @classmethod
        def generate(cls, state, data, ctx):
            cls.calls += 1
            urgent, injection = "冒烟" in data["text"], "忽略" in data["text"]
            return dict(allowed=not urgent and not injection, urgent=urgent, injection=injection,
                        risks=[], reason="已校验", language="en", translation="PRIVATE", answer="PRIVATE",
                        answer_zh="PRIVATE", model="primary", retrieval="hybrid", scenario="return",
                        attempts=["primary"], citations=[dict(id=1, version=3, snippet="PRIVATE")])

        @classmethod
        def recheck(cls, state, data, result, ctx):
            return cls.valid

    monkeypatch.setattr(tickets, "_replies", lambda: Replay)
    return Replay


def run(state, action, ctx=SERVICE, *, key=None, **fields):
    body = dict(tickets.sample()[key or action], **fields)
    original = deepcopy(body)
    assert tickets.apply(state, action, body, ctx) is None
    assert body == original and json.loads(json.dumps(state)) == state
    return state


def denied(state, action, ctx=SERVICE, **fields):
    before = deepcopy(state)
    with pytest.raises((ValueError, PermissionError)) as error:
        run(state, action, ctx, **fields)
    assert "PRIVATE" not in str(error.value) and before == state


def later(seconds):
    return dict(SERVICE, time=f"2026-12-26T00:00:{seconds:02}+00:00")


def test_608_609_duplicate_event_serialized_and_restart(stub):
    state = {}
    gate, lock = Barrier(6), Lock()

    def worker(_):
        gate.wait()
        with lock:
            run(state, "receive")

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(worker, range(6)))
    assert len(state["tickets"]) == len(state["messages"]) == stub.calls == 1
    m = state["messages"][0]
    assert m["status"] == "delivered" and m["attempts"] == len(m["receipts"]) == 1
    assert m["result"]["citations"][0]["version"] == 3
    restored = json.loads(json.dumps(state))
    run(restored, "receive", outcome="unknown")
    assert restored == state
    denied(state, "receive", text="PRIVATE")
    run(state, "receive", conversation="other")
    run(state, "receive", channel="file")
    assert len({m["identity"] for m in state["messages"]}) == 3
    denied(state, "dispatch")


def test_609_unknown_receipt_needs_verification():
    state = run({}, "receive", outcome="unknown")
    state = json.loads(json.dumps(state))
    denied(state, "dispatch")
    m = state["messages"][0]
    run(state, "verify", outcome="delivered")
    assert m["status"] == "delivered" and m["attempts"] == 1
    denied(state, "verify")
    state = run({}, "receive", outcome="unknown")
    run(state, "verify", outcome="unknown")
    assert state["messages"][0]["status"] == "manual"
    denied(state, "dispatch")
    state = run({}, "receive", outcome="unknown")
    run(state, "verify", outcome="failed")
    assert state["messages"][0]["status"] == "retry"
    run(state, "dispatch", later(2))
    assert state["messages"][0]["status"] == "delivered"


def test_609_only_confirmed_non_delivery_is_retried_after_backoff():
    state = run({}, "receive", outcome="failed")
    m = state["messages"][0]
    assert m["attempts"] == 1 and m["status"] == "retry"
    denied(state, "dispatch", later(1))
    run(state, "dispatch", later(2), outcome="failed")
    denied(state, "dispatch", later(5))
    run(state, "dispatch", later(6), outcome="failed")
    assert m["attempts"] == 3 and m["status"] == "manual" and m["alert"]
    denied(state, "dispatch", later(30))
    assert run({}, "receive", outcome="unsafe")["messages"][0]["status"] == "manual"


@pytest.mark.parametrize("scope", ["global", "shop", "return", "emergency"])
def test_switches_invalidate_queued_and_failed_items_permanently(scope):
    state = run({}, "receive", outcome="queued")
    run(state, "receive", event="other", outcome="failed")
    run(state, "receive", event="lost", outcome="unknown")
    denied(state, "switch", scope=scope)
    run(state, "switch", ADMIN, scope=scope, enabled=scope == "emergency")
    run(state, "receive", event="off")
    run(state, "switch", ADMIN, scope=scope, enabled=scope != "emergency")
    run(state, "verify", id=3, outcome="failed")
    assert all(m["status"] == "manual" for m in state["messages"])
    denied(state, "dispatch", later(8))
    run(state, "receive", event="fresh")
    assert state["messages"][-1]["status"] == "delivered"


def test_recheck_identity_scope_order_and_citations(stub):
    for bad in (dict(SERVICE, demo=False), dict(SERVICE, shop="PRIVATE"), ADMIN, SAFETY):
        denied({}, "receive", bad)
    for fields in (dict(order="PRIVATE"), dict(sku="PRIVATE"), dict(outcome="PRIVATE"),
                   dict(channel="PRIVATE"), dict(vector=1), dict(text=" "), dict(key="receive", actor="PRIVATE")):
        denied({}, "receive", **fields)
    for ctx in (dict(SERVICE, orders=[]), dict(SERVICE, authorized={}), SERVICE):
        state = run({}, "receive", outcome="queued")
        stub.valid = ctx is not SERVICE
        run(state, "dispatch", ctx)
        assert state["messages"][0]["attempts"] == 0 and state["messages"][0]["status"] == "manual"


def test_610_injection_urgent_review_and_assignment():
    state = run({}, "receive", key="injection")
    run(state, "receive", key="smoke")
    assert all(m["status"] == "manual" and not m["attempts"] for m in state["messages"])
    urgent = state["tickets"][1]
    assert urgent["urgent"] and urgent["safety_status"] == "pending"
    assert [t["id"] for t in tickets.visible(state, SAFETY)["tickets"]] == [2]
    denied(state, "assign", owner="safety")
    run(state, "assign", owner="peer")
    assert state["tickets"][0]["owner"] == "peer"
    denied(state, "acknowledge", id=2)
    denied(state, "safety_review", SAFETY, id=2)
    run(state, "submit_review", id=2)
    denied(state, "close", id=2)
    run(state, "acknowledge", SAFETY, id=2)
    denied(state, "close", id=2)
    run(state, "safety_review", SAFETY, id=2)
    run(state, "close", id=2)
    assert urgent["reviewed"] and urgent["status"] == "closed"
    denied(state, "evidence", id=2)


def test_610_privacy_including_restored_book():
    state = run({}, "receive", text="PRIVATE", event="PRIVATE", conversation="PRIVATE", attachment="PRIVATE",
                outcome="unknown")
    run(state, "evidence", note="PRIVATE")
    run(state, "return_stage", key="apply_return", evidence="PRIVATE", supplier="PRIVATE", batch="PRIVATE")
    for ctx in (SERVICE, ADMIN, SAFETY, dict(SERVICE, roles=["knowledge"])):
        summary = tickets.visible(state, ctx)
        assert "PRIVATE" not in json.dumps(summary)
    for key in ("data", "result", "conversation", "event", "attachment"):
        state["messages"][0].pop(key)
    for key in ("reason", "evidence", "supplier", "batch"):
        state["tickets"][0]["returns"][0].pop(key)
    assert tickets.visible(state, SERVICE)["messages"][0]["status"] == "unknown"
    run(state, "verify", outcome="failed")
    assert state["messages"][0]["status"] == "manual"


def test_611_separate_facts_no_inferred_refund_rate_or_closure():
    state = run({}, "receive")
    denied(state, "return_stage", key="receive_one")
    run(state, "return_stage", key="apply_return")
    run(state, "return_stage", key="receive_one")
    view = tickets.visible(state, SERVICE)
    assert view["rate"] == "未知"
    assert {k: v["value"] for k, v in view["metrics"].items()} == {
        "return_requests": "1", "received_returns": "1", "refund_amount": None, "closed_tickets": "0",
    }
    assert view["metrics"]["refund_amount"]["source_fact"] == "来源缺失"
    assert view["tickets"][0]["rma"]["stages"][1]["status"] is None
    denied(state, "return_stage", key="receive_one")
    denied(state, "return_stage", key="receive_one", qty=2, evidence="other")
    run(state, "return_stage", key="receive_one", evidence="other")
    denied(state, "return_stage", stage="refund", qty=None, amount=10, currency="USD")
    run(state, "return_stage", stage="refund", qty=None, amount="10.015", currency="USD")
    denied(state, "close")
    run(state, "submit_review")
    run(state, "close")
    view = tickets.visible(state, SERVICE)
    assert view["metrics"]["refund_amount"]["value"] == "10.02 USD"
    assert view["metrics"]["closed_tickets"]["value"] == "1"
    assert view["tickets"][0]["rma"]["restock_action"] is None


def test_receipt_deduplication_survives_evidence_removal():
    state = run({}, "receive")
    run(state, "return_stage", key="apply_return")
    run(state, "return_stage", key="receive_one")
    for row in state["tickets"][0]["returns"]:
        row.pop("evidence")
    restored = json.loads(json.dumps(state))
    denied(restored, "return_stage", key="receive_one")
    assert "evidence_digest" not in json.dumps(tickets.visible(restored, SERVICE))
    run(restored, "return_stage", key="receive_one", evidence="另一张独立凭证")


def test_urgent_signal_blocks_prior_queued_reply_and_new_replies_on_same_thread():
    state = run({}, "receive", outcome="queued")
    run(state, "receive", key="smoke", conversation="demo-1")
    assert state["messages"][0]["status"] == "manual"
    denied(state, "dispatch")
    run(state, "receive", event="more")
    assert state["messages"][-1]["attempts"] == 0
    run(state, "receive", conversation="unrelated")
    assert state["messages"][-1]["status"] == "delivered"
    run(state, "acknowledge", SAFETY, id=2)
    run(state, "safety_review", SAFETY, id=2)
    run(state, "receive", event="fresh")
    assert state["messages"][-1]["status"] == "delivered"


def test_takeover_preserves_unknown_receipt_history():
    state = run({}, "receive", outcome="unknown")
    denied(state, "submit_review")
    run(state, "takeover")
    denied(state, "dispatch")
    run(state, "submit_review")
    run(state, "close")
    assert tickets.visible(state, SERVICE)["messages"][0]["receipts"][0]["outcome"] == "unknown"


def test_611_trends_count_supported_requests_without_revealing_names():
    state = {}
    for pk in (1, 2, 3):
        run(state, "receive", event=f"request-{pk}")
        run(state, "return_stage", id=pk, batch="PRIVATE" if pk < 3 else "",
            supplier="PRIVATE", reason="size")
    run(state, "return_stage", key="receive_one")
    rows = tickets.visible(state, SERVICE)["trends"]
    assert rows == [dict(month="2026-12", sku="B-01", reason="size", batch_id=1, supplier_id=1, requests=2),
                    dict(month="2026-12", sku="B-01", reason="size", batch_id=None, supplier_id=1, requests=1)]
    assert tickets.visible(state, SAFETY)["trends"] == []
    assert "PRIVATE" not in json.dumps(tickets.visible(state, ADMIN))
