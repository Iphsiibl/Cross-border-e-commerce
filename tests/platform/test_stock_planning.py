"""T-911 ACC-601。计划与报价只传合成输入，不调用供应商、模型或 ERP。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from threading import Barrier

import pytest

from sourcing import planning


CTX = dict(shop="US-01", warehouses=["CN", "OVERSEAS", "FBA"], demo=True,
           actor="local", username="test", time="2026-12-26T08:00:00+08:00")


def submit(state, action, data, **changes):
    role = "planner" if action in ("plan", "review_plan") else "buyer"
    ctx = dict(CTX, roles=[role]) | changes
    assert planning.apply(state, action, data, ctx) is None
    assert json.loads(json.dumps(state, allow_nan=False)) == state
    return state["plans"][-1]


def test_standard_and_100_require_fresh_human_approval():
    for key, quantity in (("plan", 240), ("plan100", 100)):
        state, inputs = {}, planning.sample()
        plan = submit(state, "plan", inputs[key])
        assert plan["qty"] == quantity and not plan["ready"] and plan["status"] == "calculated"
        assert plan["effective_transit"] == 20 and plan["window_days"] == 30
        assert plan["target_date"] == "2026-09-26" and plan["target_stock"] == "300"
        assert plan["daily_avg"] == "20" and plan["net_gap"] == ("230" if key == "plan" else "100")
        assert plan["approval_route"] == "auto" and plan["amount"] == str(20 * quantity)
        assert plan["warehouses"] == CTX["warehouses"] and plan["source"]
        with pytest.raises(ValueError):
            submit(state, "review_plan", inputs["review_plan"])
        quoted = submit(state, "quotes", inputs["quotes"])
        assert not quoted["ready"] and quoted["quotes"][0]["eligible"]
        selected = submit(state, "choose", inputs["choose"], username="采购")
        assert not selected["ready"] and selected["supplier"] == "S-A"
        ready = submit(state, "review_plan", inputs["review_plan"], username="计划")
        assert ready["ready"] and ready["status"] == "ready"
        assert ready["review"]["username"] == "计划" and ready["selection"]["username"] == "采购"
        assert ready["quote"]["price"] == ready["unit_cost"] == "20"
        assert ready["quote"]["expires"] == ready["valid_until"]
        with pytest.raises(ValueError):
            submit(state, "quotes", inputs["quotes"])


def test_season_promotion_and_window_comparison_are_exact_same_sku():
    first = planning.sample()["plan"]
    state = {}
    submit(state, "plan", first)
    second = deepcopy(first)
    second.update(key="compare", erp=None)
    second["rule"].update(season="1.5", promotion="1.1")
    second["sales"][0]["is_promo"] = True
    second["stock"]["OVERSEAS"]["available"] = 50000
    plan = submit(state, "plan", second)
    assert plan["daily_avg"] == "20" and plan["window_days"] == 14
    assert plan["target_stock"] == "495" and plan["net_gap"] == "425" and plan["qty"] == 432
    assert plan["erp"] is None and plan["status"] == "calculated"
    assert state["plans"][0]["qty"] == 240 and state["plans"][0]["id"] == 1
    second["rule"]["season"] = "9"
    assert plan["rule"]["season"] == "1.5"


@pytest.mark.parametrize("condition,reason", [
    ("sales", "missing_sales"), ("stock", "negative_inventory"), ("carton", "invalid_carton"),
    ("budget", "budget_conflict"), ("shipment", "货件"), ("zero", "zero"),
])
def test_stops_defer_rather_than_reduce_or_create_orders(condition, reason):
    inputs, state = planning.sample(), {}
    plan = inputs["plan"]
    plan["erp"] = None
    if condition == "sales":
        plan["sales"] = []
    elif condition == "stock":
        plan["stock"]["FBA"]["available"] = -1
    elif condition == "carton":
        plan["rule"]["carton"] = 0
    elif condition == "budget":
        plan["rule"]["budget"] = "4799.999"
    elif condition == "shipment":
        plan["shipments"][-1]["qty"] += 1
    else:
        plan["stock"]["CN"]["available"] = 260
    result = submit(state, "plan", plan)
    assert not result["ready"] and result["message"]
    if condition == "zero":
        assert result["status"] == "zero" and result["qty"] == 0 and not result["stop_reason"]
    else:
        assert result["status"] == "stopped" and reason in (result["stop_reason"] or "") + result["message"]
    if condition == "budget":
        assert result["qty"] == 240
    with pytest.raises(ValueError):
        submit(state, "quotes", inputs["quotes"])


@pytest.mark.parametrize("field,value", [
    ("quantity_sug_purchase", 260), ("quantity_sug_purchase", 0), ("inventory_scope", "FBA"),
    ("unit", "箱"), ("window_days", 7), ("observation_date", "2026-09-17"),
])
def test_erp_mismatch_never_becomes_orderable_by_acknowledgement(field, value):
    inputs, state = planning.sample(), {}
    inputs["plan"]["erp"][field] = value
    plan = submit(state, "plan", inputs["plan"])
    assert plan["qty"] == 240 and plan["erp"][field] == value and plan["status"] == "paused"
    assert "复核" in plan["message"]
    reviewed = submit(state, "review_plan", inputs["review_plan"])
    assert reviewed["review"]["reason"] and not reviewed["ready"]
    with pytest.raises(ValueError):
        submit(state, "quotes", inputs["quotes"])


def test_quotes_filtered_before_weighting_and_preserve_evidence():
    inputs, state = planning.sample(), {}
    submit(state, "plan", inputs["plan"])
    payload = inputs["quotes"]
    first = payload["quotes"][0]
    bad = [dict(expires="2020-01-01"), dict(evidence=""), dict(moq=241), dict(carton=13),
           dict(currency="USD"), dict(price="50"), dict(lead=11), dict(quality=None), dict(compliant=False)]
    payload["quotes"] = [dict(first, supplier=f"S{i}", **change) for i, change in enumerate(bad)]
    invalid = submit(state, "quotes", payload)
    assert invalid["stop_reason"] == "no_compliant_supplier"
    assert all(not q["eligible"] and q["reasons"] and q["score"] is None for q in invalid["quotes"])
    with pytest.raises(ValueError):
        submit(state, "choose", dict(inputs["choose"], supplier="S0"))
    payload["quotes"] += [first, dict(first, supplier="S-2", price="19.999", price_score=100)]
    payload["weights"] = dict(price=100, lead=0, quality=0, delivery=0)
    quoted = submit(state, "quotes", payload)
    assert quoted["quotes"][0]["supplier"] == "S-2" and quoted["quotes"][0]["score"] == "100.00"
    selected = submit(state, "choose", dict(inputs["choose"], supplier="S-2"))
    assert selected["unit_cost"] == "19.999" and selected["amount"] == "4799.760"
    with pytest.raises(ValueError):
        submit(state, "review_plan", inputs["review_plan"], time="2100-01-01T00:00:00+00:00")


def test_unauthorized_or_forged_state_never_mutates():
    inputs, state = planning.sample(), {}
    for ctx in ({"roles": ["buyer"]}, {"warehouses": ["CN", "FBA"]}, {"demo": False}):
        with pytest.raises(PermissionError):
            submit(state, "plan", inputs["plan"], **ctx)
        assert not state
    with pytest.raises(ValueError):
        submit(state, "plan", dict(inputs["plan"], ready=True))
    submit(state, "plan", inputs["plan"])
    before = deepcopy(state)
    for ctx in ({"roles": ["planner"]}, {"warehouses": ["CN"]}, {"shop": "other"}, {"demo": False}):
        with pytest.raises(PermissionError):
            submit(state, "quotes", inputs["quotes"], **ctx)
    with pytest.raises(ValueError):
        submit(state, "quotes", dict(inputs["quotes"], weights={}))
    with pytest.raises(ValueError):
        submit(state, "quotes", dict(inputs["quotes"], plan_id=True))
    with pytest.raises(ValueError):
        submit(state, "plan", dict(inputs["plan"], sku="another"))
    assert state == before


def test_isolated_runs_deduplicate_shipment_and_do_not_modify_inputs():
    inputs = planning.sample()
    before = deepcopy(inputs)
    gate = Barrier(5)

    def run(_):
        state = {}
        gate.wait(timeout=10)
        submit(state, "plan", inputs["plan"])
        submit(state, "plan", inputs["plan"])
        assert len(state["plans"]) == 1
        return state

    with ThreadPoolExecutor(5) as pool:
        first, *rest = pool.map(run, range(5))
    assert all(first == other for other in rest) and before == inputs


def test_no_reference_is_local_and_untrusted_scope_rejected_even_when_stock_stops():
    data = planning.sample()["plan"]
    data["stock"]["CN"]["available"] = -1
    data["erp"]["store"] = "other"
    state = {}
    with pytest.raises(PermissionError):
        submit(state, "plan", data)
    assert state == {}
    del data["erp"]
    data["stock"]["CN"]["available"] = 30
    plan = submit(state, "plan", data)
    assert plan["erp"] is None and plan["qty"] == 240 and not plan["ready"]


def test_untrusted_fields_cannot_hide_in_stop_or_price_data():
    data = planning.sample()
    plan = deepcopy(data["plan"])
    plan["stock"]["CN"]["available"] = -1
    plan["rule"]["override"] = True
    with pytest.raises(ValueError):
        submit({}, "plan", plan)
    state = {}
    submit(state, "plan", data["plan"])
    data["quotes"]["quotes"][0]["quality"] = {"override": True}
    with pytest.raises(ValueError):
        submit(state, "quotes", data["quotes"])
    assert state["plans"][0]["status"] == "calculated"
