"""T-921 ACC-604、605。所有请求均为脱敏的内存回放。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from threading import Barrier

import pytest

from market import research


CTX = dict(shop="US-01", site="US", currency="USD", roles=["operator"], demo=True,
           actor="local", username="ops", time="2026-12-26T01:00:00+00:00")


def submit(state, key, *, ctx=CTX, **changes):
    data = research.sample()[key] | changes
    action = key if key in research.ACTIONS else "run" if "scenario" in data else "collect"
    assert research.apply(state, action, data, ctx) is None
    assert json.loads(json.dumps(state, allow_nan=False)) == state
    return state


def test_history_stop_and_human_review():
    state = submit({}, "run")
    five = deepcopy(state["reports"][0])
    assert len(five["stages"]) == 9 and five["score"] is None
    assert any("20" in reason and "5" in reason for reason in five["missing"])
    assert five["dimensions"]["competition"]["score"] is None
    full = submit(state, "full")["reports"][-1]
    assert full["score"] == "73.5" and full["grade"] == "B"
    assert full["profit_margin"] == "30" and full["score_version"] == "selection_score_v1.0"
    assert full["report"] and full["id"] == 2
    for key in ["launch", "retrospect"]:
        with pytest.raises(ValueError):
            submit(state, key)
    submit(state, "decide")
    submit(state, "launch")
    with pytest.raises(ValueError):
        submit(state, "retrospect", observed="2026-09-01")
    submit(state, "retrospect")
    assert full["retrospect"]["sales"] == 42 and full["retrospect"]["price_difference"] == "-10.01"
    assert full["price"] == "40" and full["decision"]["actor"] == "local"
    assert state["reports"][0] == five and "orders" not in state
    down = submit(state, "down")["reports"][-1]
    assert down["score"] is None and all(s["status"] == "跳过" and s["reason"] for s in down["stages"][2:])


def test_same_origin_conflict_resolved_without_rewriting_report():
    state = submit({}, "permit")
    for key in ["collect", "page", "file"]:
        submit(state, key)
    assert len(state["records"]) == 3
    assert submit(state, "full")["reports"][-1]["evidence_count"] == 1
    submit(state, "manual")
    conflict = state["conflicts"][0]
    assert conflict["refs"] == [1, 2, 3, 4] and conflict["status"] == "pending"
    pending = submit(state, "full")["reports"][-1]
    assert pending["pending"] and pending["score"] is None and pending["grade"] is None
    assert pending["dimensions"]["profit"]["score"] is None and pending["evidence_count"] == 2
    assert "73.5" not in pending["report"]
    for key, changes in (("resolve", dict(record_id=99)), ("resolve", dict(reason=" ")), ("decide", {})):
        with pytest.raises(ValueError):
            submit(state, key, **changes)
    submit(state, "resolve")
    restored = submit(state, "full")["reports"][-1]
    assert restored["score"] == "73.5" and not restored["pending"] and pending["pending"]
    assert conflict["reason"] and conflict["actor"] and conflict["status"] == "resolved"
    assert state["records"][-1]["price"] != state["records"][0]["price"]


@pytest.mark.parametrize("key,status,attempts", [
    ("denied", "denied", 1), ("rate", "limited", 3), ("empty", "isolated", 1),
])
def test_failures_do_not_overwrite_snapshot(key, status, attempts):
    state = submit(submit({}, "permit"), "collect")
    batch = submit(state, key, observed="2026-10-01")["batches"][-1]
    assert batch["status"] == status and batch["attempts"] == attempts
    assert batch["last_observed"] == "2026-09-30" and batch["reason"] and state["alerts"]
    assert len(state["records"]) == 1
    if key == "rate":
        assert batch["waits"][:2] == [5, 5]


@pytest.mark.parametrize("change", [dict(currency=""), dict(price=None), dict(variant=[]),
                                    dict(extra="secret"), dict(price="1e99"), dict(price=True)])
def test_quarantine_entire_batch_on_drift(change):
    row = json.loads(research.sample()["collect"]["responses"][0]["body"])
    state = submit({}, "permit")
    submit(state, "collect", responses=[dict(status=200, body=json.dumps([row, row | change]))])
    assert not state.get("records") and state["batches"][0]["status"] == "isolated"
    assert "secret" not in json.dumps(state)


def test_permission_target_redirect_and_rate_controls():
    for permit in [None, dict(enabled=False), dict(robots=False), dict(terms=False),
                   dict(expires="2026-12-25"), dict(methods=["api"]), dict(fields=["price"])]:
        state = {} if permit is None else submit({}, "permit", **permit)
        with pytest.raises(PermissionError):
            submit(state, "page")
    state = submit({}, "permit")
    for target in ["https://other.example/", "http://demo.example/", "https://name:pass@demo.example/"]:
        with pytest.raises(PermissionError):
            submit(state, "collect", url=target)
    for first in [dict(status=302, location="https://other.example/"),
                  dict(status=200, body="<title>CAPTCHA</title>")]:
        submit(state, "collect", responses=[first] + research.sample()["collect"]["responses"])
        assert state["batches"][-1]["status"] == "denied" and state["batches"][-1]["attempts"] == 1
    with pytest.raises(PermissionError):
        submit(state, "full", ctx=CTX | {"demo": False})
    with pytest.raises(PermissionError):
        submit(state, "run", ctx=CTX | {"roles": ["buyer"]})


def test_custom_same_pipeline_and_input_gates():
    state = submit({}, "permit")
    ctx = CTX | {"demo": False}
    custom = submit(state, "custom", ctx=ctx)["reports"][-1]
    assert custom["score"] == "73.5" and custom["permit_id"] == 1
    data = research.sample()["custom"]["dataset"]
    for key, count in [("trend", 23), ("competitors", 4)]:
        report = submit(state, "custom", ctx=ctx, dataset=data | {key: data[key][:count]})["reports"][-1]
        assert report["score"] is None and report["missing"]
    unrated = submit(state, "custom", ctx=ctx, reason="")["reports"][-1]
    assert unrated["pending"] and unrated["score"] is None
    with pytest.raises(ValueError):
        submit(state, "custom", dataset=data | {"path": "/untrusted"})


def test_parallel_replays_do_not_mix_authorized_sources():
    barrier = Barrier(2)

    def replay(key):
        state = submit({}, "permit")
        barrier.wait(timeout=10)
        return submit(state, key)["reports"][0]["score"]

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(replay, ["run", "full"])) == [None, "73.5"]


def test_rate_recovery_redirect_timeout_and_site_isolation():
    state = submit({}, "permit")
    responses = [dict(status=429, retry_after=9), dict(status=302, location="https://demo.example/redirect")]
    submit(state, "collect", responses=responses + research.sample()["collect"]["responses"])
    assert state["records"][0]["url"].endswith("/redirect")
    first = state["batches"][0]
    assert first["attempt_times"][1].startswith("2026-12-26T01:00:09")
    submit(state, "collect", responses=[dict(status=200, elapsed=11)], observed="2026-10-02")
    assert state["batches"][-1]["reason"] == "回放超时"
    assert state["batches"][-1]["last_observed"] == "2026-09-30"
    submit(state, "permit", site="second.example")
    submit(state, "collect", site="second.example", url="https://second.example/", observed="2026-10-01")
    assert state["batches"][-1]["last_observed"] is None
    assert state["batches"][-1]["attempt_times"] == [CTX["time"]]
    submit(state, "collect", observed="2026-10-02")
    assert state["batches"][-1]["last_observed"] == "2026-09-30"
    assert [r["observed"] for r in state["records"]] == ["2026-09-30", "2026-10-01", "2026-10-02"]


def test_unrated_price_revocation_and_recovery():
    state = submit({}, "permit")
    submit(state, "collect", reason="")
    assert submit(state, "full")["reports"][-1]["pending"]
    submit(state, "file")
    assert submit(state, "full")["reports"][-1]["score"] == "73.5"
    submit(state, "permit", enabled=False)
    with pytest.raises(PermissionError):
        submit(state, "file")
    revoked = submit(state, "full")["reports"][-1]
    assert revoked["score"] is None and revoked["pending"]
    assert state["reports"][1]["score"] == "73.5"


def test_distinct_spec_currency_date_and_keyword_not_a_conflict():
    state = submit(submit({}, "permit"), "collect")
    row = json.loads(research.sample()["manual"]["responses"][0]["body"])
    for change in [dict(variant="blue"), dict(spec="6L"), dict(currency="CAD"), dict(product="OTHER")]:
        submit(state, "manual", responses=[dict(status=200, body=json.dumps(row | change))])
    submit(state, "manual", observed="2026-10-02")
    submit(state, "manual", keyword="宠物食品")
    report = submit(state, "full")["reports"][-1]
    assert not state.get("conflicts") and report["refs"] == [1]
    assert report["score"] == "73.5"


def test_custom_missing_data_never_uses_demo_records_or_private_paths():
    state = submit({}, "permit")
    data = research.sample()["custom"]["dataset"]
    report = submit(state, "custom", dataset={"keywords": ["人工关键词"]})["reports"][-1]
    assert report["score"] is None and not report["price"] and not report["cost"]
    for key in ("competitors", "quotes", "reviews", "trend"):
        invalid = deepcopy(data)
        invalid[key][0]["data_path"] = "/untrusted"
        with pytest.raises(ValueError):
            submit(state, "custom", dataset=invalid)
    with pytest.raises(ValueError):
        submit(state, "custom", dataset=data | {"expenses": data["expenses"] | {"cost": "1e100"}})
    submit(state, "permit", fields=["price"])
    with pytest.raises(PermissionError):
        submit(state, "custom")


def test_low_margin_stops_and_pending_decisions_do_not_launch():
    state = submit({}, "permit")
    data = research.sample()["custom"]["dataset"]
    data["expenses"]["price"] = "20"
    report = submit(state, "custom", dataset=data)["reports"][-1]
    assert report["score"] is None and report["stages"][-2]["status"] == "跳过"
    submit(state, "decide", report_id=1, decision="补证")
    with pytest.raises(ValueError):
        submit(state, "launch", report_id=1)
