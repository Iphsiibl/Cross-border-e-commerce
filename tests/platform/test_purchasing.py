"""FR-098。纯状态转换通过调用方的同店事务串行提交。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from threading import Barrier, Lock

import pytest

from sourcing import purchasing as buy


PEOPLE = {"alice": ["buyer"], "bob": ["manager"], "chris": ["controller"],
          "dave": ["director"], "emma": ["planner"], "fred": ["buyer"]}


def context(name="alice", **changes):
    return dict(shop="US-01", demo=True, actor=name, username=name, roles=PEOPLE[name],
                authorized=PEOPLE, warehouses=["CN", "FBA", "OVERSEAS"], time="2026-12-26T13:00:00+08:00") | changes


def initial(price="20", *, demo=True):
    from decimal import Decimal
    return {"plans": [dict(id=1, ready=True, status="ready", shop="US-01", warehouse="CN",
                           warehouses=["CN", "FBA", "OVERSEAS"], unit="件", sku="A", key="demo-100",
                           as_of="2026-09-16", qty=100, unit_cost=price, amount=str(Decimal(price) * 100),
                           supplier="S-A", quote=dict(supplier="S-A", currency="CNY", price=price,
                                                     moq=50, carton=10, expires="2099-12-31",
                                                     eligible=True, compliant=True, evidence="演示报价凭据"),
                           currency="CNY", valid_until="2099-12-31", budget="1000000", demo=demo)]}


def run(state, action, name="alice", *, ctx=None, **changes):
    data = buy.sample()[action] | changes
    assert buy.apply(state, action, data, ctx or context(name)) is None
    assert json.loads(json.dumps(state)) == state
    return state["purchases"][0]


def denied(state, *args, error=ValueError, **kwargs):
    before = deepcopy(state)
    with pytest.raises(error, match="[一-龥]"):
        run(state, *args, **kwargs)
    assert state == before


def approved(**ctx):
    state = initial(**ctx)
    for action, name in [("draft", "alice"), ("submit", "alice"), ("approve", "bob")]:
        run(state, action, ctx=context(name, **ctx))
    return state


@pytest.mark.parametrize("changes", [
    {"ready": False}, {"qty": 0}, {"qty": True}, {"currency": "USD"}, {"amount": "9"},
    {"supplier": "换供应商"}, {"valid_until": "2020-02-01"}, {"budget": "100"},
])
def test_invalid_or_unreviewed_plans_are_stopped(changes):
    state = initial()
    state["plans"][0].update(changes)
    denied(state, "draft")


def test_602_idempotency_authority_and_policy():
    state = initial()
    denied(state, "draft", role="buyer")
    denied(state, "draft", ctx=context(roles=["viewer"]), error=PermissionError)
    denied(state, "draft", ctx=context(warehouses=["CN"]), error=PermissionError)
    denied(state, "draft", ctx=context(shop="US-02"), error=PermissionError)
    run(state, "draft")
    run(state, "draft")
    assert len(state["purchases"]) == 1
    denied(state, "draft", key="新键")
    denied(state, "submit", "fred", error=PermissionError)
    denied(state, "execute")
    denied(state, "approve", "bob")
    run(state, "submit")
    for user in (context("bob", actor="alice"), context("bob", username="alice"), context()):
        denied(state, "approve", ctx=user, error=PermissionError)
    po = run(state, "approve", "bob")
    assert po["status"] == "approved" and po["risk"] == "low"
    revoked = PEOPLE | {"bob": []}
    denied(state, "execute", ctx=context(authorized=revoked), error=PermissionError)
    denied(state, "execute", ctx=context(authorized=PEOPLE | {"alice": []}), error=PermissionError)
    denied(state, "execute", ctx=context(time="2100-01-01T00:00:00Z"))
    po["policy_version"] = "old"
    denied(state, "execute")


def test_high_value_serial_nodes_recheck_and_reset_after_change():
    state = initial("5000.0001")
    assert run(state, "draft")["chain"] == ["manager", "controller", "director"]
    assert run(state, "submit")["next_node"] == "manager"
    denied(state, "approve", "chris", error=PermissionError)
    run(state, "approve", "bob")
    denied(state, "approve", ctx=context("chris", actor="bob"), error=PermissionError)
    denied(state, "execute")
    run(state, "approve", "chris")
    run(state, "approve", "dave")
    denied(state, "revise", qty=51)
    denied(state, "revise", qty=200)
    revised = run(state, "revise", qty=50)
    assert revised["status"] == "draft" and revised["revision"] == 2 and revised["risk"] == "medium"
    denied(state, "execute")
    run(state, "submit")
    run(state, "approve", "bob")
    done = run(state, "execute", "fred")
    assert done["status"] == "confirmed" and done["amount"] == "250000.0050"
    assert len({e["approval_id"] for e in done["events"]}) == 2


@pytest.mark.parametrize("phase", ["draft", "pending", "approved"])
def test_rejection_terminates_unexecuted_po(phase):
    state = initial("5000")
    assert run(state, "draft")["risk"] == "medium"
    if phase != "draft":
        run(state, "submit")
    if phase == "approved":
        run(state, "approve", "bob")
    denied(state, "reject", ctx=context("bob", actor="alice"), error=PermissionError)
    assert run(state, "reject", "bob")["status"] == "rejected"
    denied(state, "execute")
    assert run(state, "draft", key="new-key")["status"] == "rejected"
    assert len(state["purchases"]) == 2


def test_five_serialized_requests_generate_one_simulated_receipt():
    state = approved()
    gate = Barrier(5)
    lock = Lock()

    def attempt(_):
        gate.wait(timeout=5)
        with lock:
            return run(state, "execute")["receipt"]

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(attempt, range(5)))
    assert len(set(results)) == 1 and results[0].startswith("SIM-")
    po, = state["purchases"]
    assert sum(e["action_type"] == "erp_write" for e in po["events"]) == 1
    assert sum(e["outcome"] == "duplicate" for e in po["events"]) == 4
    assert all(e["idempotency_key"] == po["key"] and e["policy_version"] == po["policy_version"]
               and e["actor"] and e["time"] and e["object_ref"] for e in po["events"])


@pytest.mark.parametrize("scenario", ["unknown", "timeout", "reject"])
def test_unknown_can_only_be_queried(scenario):
    state = approved()
    sent = run(state, "execute", scenario=scenario)
    if scenario == "reject":
        assert sent["status"] == "failed" and sent["receipt"]
        denied(state, "execute")
        denied(state, "draft", key="new-key")
        return
    assert sent["status"] == "checking" and not sent["receipt"]
    denied(state, "revise", qty=50)
    denied(state, "draft", key="new-key")
    denied(state, "execute")
    denied(state, "verify", key="different")
    checked = run(state, "verify")
    if scenario == "unknown":
        assert run(state, "verify")["status"] == "checking"
        assert not checked["receipt"]
    else:
        assert checked["receipt"] and checked["status"] == "confirmed"
    assert sum(e["action"] == "execute" for e in checked["events"]) == 1


def test_603_partial_duplicate_receipts_alerts_and_closure():
    state = approved()
    run(state, "execute")
    denied(state, "ship", "emma", qty=101)
    run(state, "ship", "emma", eta="2026-12-20")
    denied(state, "receive", "emma", qty=101)
    run(state, "receive", "emma")
    run(state, "receive", "emma")
    denied(state, "receive", "emma", qty=40)
    denied(state, "inspect", "emma", qty=61)
    denied(state, "stock", "emma")
    run(state, "inspect", "emma")
    partial = run(state, "stock", "emma")
    assert [partial[k] for k in ("outstanding", "pending", "stocked")] == [40, 5, 55]
    assert partial["shipments"][0]["alerts"] and partial["shipments"][0]["delayed"]
    denied(state, "close", "emma")
    run(state, "exception", "emma")
    for action, qty in (("receive", 40), ("inspect", 45), ("stock", 45)):
        run(state, action, "emma", qty=qty, evidence=action + "-2")
    denied(state, "close", "emma", confirm=1)
    end = run(state, "close", "emma")
    assert end["status"] == "closed" and end["stocked"] == 100 and end["pending"] == end["outstanding"] == 0
    assert any(e["action"] == "exception" and e["reason"] for e in end["events"])
    assert "inventory" not in state and "fba_available" not in end


def test_business_has_no_external_receipt_or_stock_recognition():
    state = approved(demo=False)
    denied(state, "execute", ctx=context(demo=False), scenario="timeout")
    po = run(state, "execute", ctx=context(demo=False))
    assert po["mode"] == "local" and not po["receipt"] and po["status"] == "confirmed"
    for action in ("ship", "receive", "inspect", "stock"):
        run(state, action, qty=100, ctx=context("emma", demo=False))
    denied(state, "close", ctx=context("emma", demo=False))
    assert "inventory" not in state


def test_supplier_master_and_missing_quote_evidence(monkeypatch):
    for change in (dict(eligible=False), dict(compliant=False), dict(evidence="")):
        state = initial()
        state["plans"][0]["quote"].update(change)
        denied(state, "draft")
    state = initial()
    state["plans"][0]["supplier"] = state["plans"][0]["quote"]["supplier"] = "SUP-X"
    run(state, "draft")
    run(state, "submit")
    run(state, "approve", "bob")
    refused = run(state, "execute")
    assert refused["status"] == "failed" and "供应商" in refused["receipt"]
    assert not any(e["action_type"] == "erp_write" for e in refused["events"])
    monkeypatch.setattr(buy, "DEFAULT_RELEASE_MANIFEST", {})
    denied(initial(), "draft")


def test_distinct_shipment_bounds_and_deduplication():
    state = approved()
    run(state, "execute")
    run(state, "ship", "emma", qty=60)
    run(state, "ship", "emma", qty=60)
    run(state, "ship", "emma", qty=40, shipment="S2", evidence="发货单2")
    denied(state, "receive", "emma", shipment="S2", qty=60)
    run(state, "receive", "emma")
    denied(state, "inspect", "emma", shipment="S2", qty=40)
    denied(state, "inspect", "emma", evidence=buy.sample()["receive"]["evidence"])
    run(state, "inspect", "emma", qty=60)
    run(state, "stock", "emma", qty=60)
    for action in ("receive", "inspect", "stock"):
        run(state, action, "emma", shipment="S2", qty=40, evidence=action + "-2")
    result = run(state, "close", "emma")
    assert [s["stocked"] for s in result["shipments"]] == [60, 40]
    assert result["shipped"] == result["received"] == result["stocked"] == 100
