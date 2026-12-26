"""ACC-595 合成账期 A 和独立反例。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import localcontext
import json
from threading import Barrier

import pytest

from imports.preview import Scope, preview
from imports.samples import sample_file
from periods.settlement import calculate


PERIOD = "2026-11"


@pytest.fixture
def rows():
    entries = []
    for kind in ("expected", "actual", "orders", "fees", "rates"):
        result = preview(sample_file(kind, "json"), "json", kind=kind, period=PERIOD,
                         scope=Scope("DEMO", "US-01", True), source="合成样例 A")
        for row in result.rows:
            entries.append({"id": len(entries) + 1, "record_id": row.values["record_id"],
                            "source": "合成样例 A", "kind": kind, "values": row.values,
                            "period": PERIOD, "status": row.status, "line": row.line})
    return entries


def run(rows):
    return calculate(rows, period=PERIOD, currency="USD")


def test_t1_and_t2_are_reproducible_and_traceable(rows):
    t1 = run(rows)
    assert json.loads(json.dumps(t1)) == t1
    assert t1["status"] == "待核对"
    assert t1["totals"] == [{"currency": "USD", "expected": "820.00", "actual": "830.00",
                             "difference": "10.00"}]
    assert t1["expanded"] == ["O1"]
    assert t1["unmatched"] == []
    assert sorted(pair["refs"] for pair in t1["matched"]) == [[1, 5], [2, 6], [3, 7], [4, 8]]
    diff, = t1["differences"]
    assert diff["order_no"] == "O1" and diff["detail_id"] == "L3"
    assert diff["transaction_type"] == "退款" and diff["period"] == PERIOD
    assert diff["order_record_id"] == "P3" and diff["settlement_record_id"] == "S3"
    assert (diff["expected"], diff["actual"], diff["difference"]) == ("-100.00", "-90.00", "10.00")
    assert diff["refs"] == [3, 7] and diff["pending_review"]
    assert diff["rate_version"] is None and diff.get("confirmed_cause") is None
    assert diff["hypothesis"] and "费率" in diff["next_step"]
    corrected = deepcopy(rows)
    corrected[6]["values"]["amount"] = "100"
    corrected[6]["id"] = 27
    t2 = run(corrected)
    assert t2["status"] == "已对账"
    assert t2["differences"] == []
    assert t2["totals"] == [{"currency": "USD", "expected": "820.00", "actual": "820.00",
                             "difference": "0.00"}]
    assert [3, 27] in [pair["refs"] for pair in t2["matched"]]
    assert run(rows[::-1]) == t1


@pytest.mark.parametrize("changes", [
    {"detail_id": None}, {"currency": "EUR"}, {"transaction_type": None}, {"order_no": None},
    {"period": None}, {"amount": None}, {"settlement_period": None},
])
def test_s2_never_guessed_or_zero_filled(rows, changes):
    rows[5]["values"].update(changes)
    result = run(rows)
    assert len(result["matched"]) == 3
    assert sorted(item["refs"] for item in result["unmatched"]) == [[2], [6]]
    assert all(item["reason"] for item in result["unmatched"])
    assert all(item["difference"] is None for item in result["totals"])
    if "currency" in changes:
        by_currency = {item["currency"]: item for item in result["totals"]}
        assert by_currency["EUR"]["actual"] == "350.00"
        assert by_currency["EUR"]["expected"] is None
        assert by_currency["USD"]["actual"] == "480.00"
    if "amount" in changes:
        assert result["totals"][0]["actual"] is None


@pytest.mark.parametrize("field", ["original_period", "settlement_period"])
def test_cross_period_does_not_change_historical_month(rows, field):
    rows[6]["values"][field] = "2026-12"
    result = run(rows)
    assert not result["differences"]
    assert result["totals"][0]["difference"] is None
    assert result["totals"][0]["actual"] is None
    assert sorted(item["refs"] for item in result["unmatched"]) == [[3], [7]]
    actual = next(item for item in result["unmatched"] if item["record_id"] == "S3")
    assert "跨期" in actual["reason"] and "2026-12" in actual["reason"] and PERIOD in actual["reason"]


def test_missing_actual_file_is_unreconciled(rows):
    result = run([row for row in rows if row["kind"] != "actual"])
    assert result["status"] == "未对账"
    assert not result["matched"] and not result["differences"]
    assert len(result["unmatched"]) == 4
    assert result["totals"] == [{"currency": "USD", "expected": "820.00", "actual": None,
                                 "difference": None}]


@pytest.mark.parametrize("sign", [None, "未知"])
def test_unknown_sign_stops_entire_reconciliation(rows, sign):
    rows[6]["values"]["sign_semantics"] = sign
    result = run(rows)
    assert result["status"] == "未对账"
    assert not result["matched"] and not result["differences"]
    assert result["totals"][0]["actual"] is None and result["totals"][0]["difference"] is None
    assert any("收扣" in item["reason"] for item in result["unmatched"])


@pytest.mark.parametrize("amount", ["400", None])
def test_duplicate_cannot_be_hidden_by_an_incomplete_amount(rows, amount):
    duplicate = deepcopy(rows[4])
    duplicate.update(id=31, record_id="S5")
    duplicate["values"].update(record_id="S5", amount=amount)
    result = run([*rows, duplicate])
    assert sorted(item["refs"] for item in result["unmatched"]) == [[1], [5], [31]]
    assert result["totals"][0]["difference"] is None


def test_only_unique_composite_key_can_omit_both_detail_ids(rows):
    for i in (0, 3, 4, 7):
        rows[i]["values"]["detail_id"] = None
    result = run(rows)
    assert sorted(item["refs"] for item in result["unmatched"]) == [[1], [5]]
    assert [4, 8] in [item["refs"] for item in result["matched"]]


def test_sorting_rate_conflict_and_independent_source_ids(rows):
    rows[4]["values"].update(amount="399", rate_version="R2")
    rows[5]["values"].update(amount="360", record_id="S1")
    rows[5].update(record_id="S1", source="其他来源")
    rows[7]["values"].update(amount="200", rate_version=None)
    result = run(rows)
    assert [d["refs"] for d in result["differences"]] == [[4, 8], [2, 6], [3, 7], [1, 5]]
    rates = result["differences"][-1]
    assert rates["rate_version"] is None and rates["pending_review"]
    assert rates["order_rate_version"] == "R1" and rates["settlement_rate_version"] == "R2"
    assert result["differences"][0]["rate_version"] == "R1"


def test_subcent_impact_sorted_before_rounding_and_totals_use_raw_values(rows):
    rows[4]["values"]["amount"] = "400.003"
    rows[5]["values"]["amount"] = "350.004"
    with localcontext() as context:
        context.prec = 2
        result = run(rows)
    assert [d["detail_id"] for d in result["differences"]] == ["L3", "L2", "L1"]
    assert result["totals"][0]["actual"] == "830.01"
    assert result["totals"][0]["difference"] == "10.01"


def test_concurrent_calculation_keeps_inputs_and_results_isolated(rows):
    baseline = deepcopy(rows)
    expected = run(rows)
    barrier = Barrier(5)

    def concurrent_run(_):
        barrier.wait(timeout=10)
        return run(rows)

    with ThreadPoolExecutor(max_workers=5) as pool:
        assert list(pool.map(concurrent_run, range(5))) == [expected] * 5
    assert baseline == rows
