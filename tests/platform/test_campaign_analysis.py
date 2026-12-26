"""FR-099。仅使用离线文件事实、受控岗位和本地实验记录。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from threading import Barrier, Lock

import pytest

from campaigns import analysis as ads


OP = dict(shop="US-01", site="US", timezone="America/Los_Angeles", demo=True,
          actor="运营甲", username="运营甲", roles=["operator"], time="2026-12-26T13:00:00+08:00",
          links={"profits": [], "inventory": []})
LEAD = dict(OP, actor="负责人乙", username="负责人乙", roles=["ads_lead"])


def run(state, action, ctx=OP, *, source_key=None, **changes):
    data = ads.sample()[source_key or action] | changes
    before = deepcopy(data)
    assert ads.apply(state, action, data, ctx) is None
    assert data == before and json.loads(json.dumps(state)) == state
    return state


def blocked(state, action, ctx=OP, *, error=ValueError, **changes):
    original = deepcopy(state)
    with pytest.raises(error):
        run(state, action, ctx, **changes)
    assert state == original


def test_606_group_and_drill_are_scope_safe_and_do_not_repeat_totals():
    rows = ads.sample()["report"]["rows"]
    first = rows[0]
    rows.extend([
        dict(first, window=14), dict(first, currency="CNY"),
        dict(first, group="", keyword="", term="", sku=""),
        dict(first, window=None), dict(first, currency=None), dict(first, campaign=""),
        dict(first, date=None),
    ])
    report = run({}, "report", rows=rows)["reports"][0]
    assert len(report["groups"]) == 3 and len(report["blocked"]) == 5
    assert all(r["reason"] for r in report["blocked"])
    base, = (g for g in report["groups"] if g["currency"] == "USD" and g["window"] == 7)
    assert base["spend"] == "40.00" and base["sales"] == "250.00" and base["acos"] == "16.00%"
    assert base["refs"] == [1, 2] and base["mature"]
    assert {row["level"] for row in base["drill"]} == {"group", "keyword", "term", "sku"}
    assert all(set(row["refs"]) <= {1, 2} for row in base["drill"])
    assert base["row_mean"]["acos"] == "15.00%" and "错误" in base["row_mean_note"]
    assert "acos" not in report


def test_null_denominators_low_sample_and_missing_total():
    rows = ads.sample()["report"]["rows"]
    for row in rows:
        row.update(impressions=0, clicks=0, orders=0, spend="0", sales="0", total_sales=None)
    state = run({}, "report", rows=rows)
    group = state["reports"][0]["groups"][0]
    assert all(group[k] is None for k in ("ctr", "cvr", "cpc", "roas", "acos", "tacos"))
    assert "预算上限" in "".join(group["notes"])
    blocked(state, "propose")
    partial = ads.sample()["report"]["rows"]
    partial[1]["total_sales"] = None
    group = run({}, "report", rows=partial)["reports"][0]["groups"][0]
    assert group["tacos"] is None and group["acos"] == "16.00%"


@pytest.mark.parametrize("change", [
    {"spend": "0.001"}, {"spend": 5.0}, {"sales": "-1"}, {"orders": True},
    {"impressions": -1}, {"total_sales": "-1"}, {"tool": "force_write"},
])
def test_invalid_facts_never_commit_a_partial_batch(change):
    rows = ads.sample()["report"]["rows"]
    rows[0].update(change)
    blocked({}, "report", rows=rows)


def test_cross_shop_dates_actor_and_unknown_timezone():
    rows = ads.sample()["report"]["rows"]
    rows[0]["shop"] = "US-02"
    blocked({}, "report", rows=rows, error=PermissionError)
    blocked({}, "report", cutoff="2099-12-30")
    blocked({}, "report", LEAD, error=PermissionError)
    blocked({}, "report", actor="伪造")
    state = run({}, "report", dict(OP, timezone="unknown"))
    assert not state["reports"][0]["groups"][0]["mature"]
    blocked(state, "propose")


def test_links_require_exact_authorized_scope_and_no_cached_values():
    profit = dict(snapshot_id=1, period="2026-11", sku="A-01", currency="USD",
                  contribution_profit="191.98", net_sales="9807.67", cutoff="2026-12-09T10:00:00Z")
    stock = dict(plan_id=1, sku="A-01", as_of="2026-11-30", available=789123, source="独立库存来源")
    state = run({}, "report", source_key="linked_report")
    blocked(state, "propose", source_key="linked_propose", error=PermissionError)
    for change in ({"sku": "B"}, {"currency": "EUR"}, {"period": "2026-10"}):
        ctx = dict(OP, links=dict(profits=[profit | change], inventory=[stock]))
        blocked(state, "propose", ctx, source_key="linked_propose", error=PermissionError)
    ctx = dict(OP, links=dict(profits=[profit], inventory=[dict(stock, as_of="2026-11-29")]))
    blocked(state, "propose", ctx, source_key="linked_propose", error=PermissionError)
    ctx = dict(OP, links=dict(profits=[profit], inventory=[stock]))
    run(state, "propose", ctx, source_key="linked_propose")
    proposal, = state["proposals"]
    assert proposal["snapshot_id"] == proposal["plan_id"] == 1 and proposal["sku"] == "A-01"
    for value in ("191.98", "9807.67", "789123", "独立库存来源"):
        assert value not in str(state)


def test_607_no_self_approval_or_two_variables_and_no_writes():
    state = run({}, "report")
    for bad in (dict(variable=["bid", "budget"]), dict(bid="2"), dict(variable="payment"),
                dict(why=" "), dict(rollback=""), dict(stop_acos="NaN"), dict(stop_acos="-1"),
                dict(before="1", after="1.00"), dict(report_id=True), dict(end="2020-01-01")):
        blocked(state, "propose", **bad)
    run(state, "propose")
    blocked(state, "record", source_key="record")
    for actor in (OP, dict(LEAD, actor=OP["actor"]), dict(LEAD, username=OP["actor"])):
        blocked(state, "decide", actor, error=PermissionError)
    run(state, "decide", LEAD)
    blocked(state, "decide", LEAD)
    proposal = deepcopy(state["proposals"][0])
    assert proposal["status"] == "approved" and proposal["reviewer"] == LEAD["username"]
    assert not {"execution", "receipt", "executed"} & set(proposal)
    run(state, "report", source_key="after")
    run(state, "record", promotion=True)
    review, = state["experiments"]
    assert review["stop"] and review["rollback"] and review["baseline_acos"] == "16.00%"
    assert "促销" in review["conclusion"] and "归因" in review["conclusion"]
    assert review["start"] == proposal["start"] and review["end"] == proposal["end"]
    assert state["proposals"][0] == proposal and set(state) == {"reports", "proposals", "experiments"}
    blocked(state, "record")


def test_stop_line_uses_raw_ratio_and_does_not_claim_causality():
    state = run({}, "report")
    run(state, "propose", stop_acos="25")
    run(state, "decide", LEAD)
    after = ads.sample()["after"]["rows"]
    for row in after:
        row.update(spend="24.99", sales="99.97")
    run(state, "report", source_key="after", rows=after)
    run(state, "record", promotion=False, interference="")
    review, = state["experiments"]
    assert review["observed_acos"] == "25.00%" and review["stop"] is False
    assert "因果" in review["conclusion"]


@pytest.mark.parametrize("field,value", [
    ("currency", "EUR"), ("window", 14), ("sku", "B"), ("campaign", "其他活动"), ("term", "其他词"),
])
def test_only_comparable_intervals_can_be_reviewed(field, value):
    state = run({}, "report")
    run(state, "propose")
    run(state, "decide", LEAD)
    altered = [dict(row, **{field: value}) for row in ads.sample()["after"]["rows"]]
    run(state, "report", source_key="after", rows=altered)
    blocked(state, "record")


def test_serialized_approval_keeps_one_decision():
    state = run({}, "report")
    run(state, "propose")
    barrier, lock = Barrier(2), Lock()

    def race(approve):
        barrier.wait(timeout=5)
        with lock:
            try:
                run(state, "decide", LEAD, approve=approve)
                return True
            except ValueError:
                return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(race, (True, False))) == 1
    assert state["proposals"][0]["status"] in {"approved", "rejected"}


def test_repeated_facts_once_and_negative_term_requires_sample():
    rows = ads.sample()["report"]["rows"]
    rows.append(dict(rows[0]))
    state = run({}, "report", rows=rows)
    group = state["reports"][0]["groups"][0]
    assert group["spend"] == "40.00" and group["tacos"] == "10.00%"
    assert state["reports"][0]["blocked"][0]["line"] == 3
    changes = dict(variable="negative_keyword", before="", after=rows[0]["term"])
    run(state, "propose", **changes)
    assert state["proposals"][0]["level"] == "L2"
    for row in rows:
        row.update(clicks=10, orders=1)
    poor = run({}, "report", rows=rows)
    blocked(poor, "propose", **changes)
    blocked(poor, "propose", **dict(changes, after="其他搜索词"))


def test_no_review_from_incomplete_observation_window():
    state = run({}, "report")
    run(state, "propose", variable="budget")
    run(state, "decide", LEAD)
    after = ads.sample()["after"]
    run(state, "report", source_key="after", rows=after["rows"][:1])
    blocked(state, "record")


def test_maturity_boundary_and_zero_after_sales():
    cutoff = ads.sample()["report"]["cutoff"]
    state = run({}, "report", cutoff="2026-11-08")
    assert not state["reports"][0]["groups"][0]["mature"]
    blocked(state, "propose")
    state = run({}, "report", cutoff=cutoff)
    run(state, "propose")
    run(state, "decide", LEAD)
    rows = [dict(row, sales="0") for row in ads.sample()["after"]["rows"]]
    run(state, "report", source_key="after", rows=rows)
    run(state, "record")
    assert state["experiments"][0]["stop"] is None
    assert "不可判断" in state["experiments"][0]["conclusion"]
