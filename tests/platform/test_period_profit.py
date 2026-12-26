"""ACC-594。仅传入同一快照的标准值，不读取活跃批次或当前汇率。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import localcontext
import json
from threading import Barrier

import pytest

from imports.samples import FIELDS, sample_file
from periods.profit import calculate


@pytest.fixture
def rows():
    result = []
    for kind in FIELDS:
        for line, values in enumerate(json.loads(sample_file(kind, "json")), 1):
            result.append({
                "kind": kind, "record_id": values["record_id"], "source": kind + "原表",
                "id": len(result) + 1, "line": line, "period": "2026-11", "values": values,
            })
    return result


def report(rows, currency="USD"):
    return calculate(rows, period="2026-11", currency=currency)


def test_a_scopes_refs_and_settlement_are_independent(rows):
    before = deepcopy(rows)
    result = report(rows)
    assert json.loads(json.dumps(result)) == result and rows == before
    assert result["groups"] == [{
        "currency": "USD", "net_sales": "1050.00", "contribution_profit": "380.00",
        "contribution_rate": "36.19%", "computed": 2, "excluded": 0, "partial": False,
    }]
    assert [(s["sku"], s["net_sales"], s["contribution_profit"], s["contribution_rate"])
            for s in result["skus"]] == [
        ("A-01", "850.00", "300.00", "35.29%"), ("B-01", "200.00", "80.00", "40.00%"),
    ]
    first, second = result["orders"]
    assert first["order_no"] == "O1" and first["line_no"] == "001"
    assert first["contribution_profit"] == "300.00" and second["contribution_profit"] == "80.00"
    assert first["computed"] and second["computed"] and not result["unallocated"]
    assert first["erp_comparison"] is second["erp_comparison"] is None
    assert set(first["refs"]) == {1, 3, 4, 5, 6, 11} and set(second["refs"]) == {2, 7, 8, 9, 10}
    assert first["rate"] == {"rate": "7", "rate_date": "2026-11-10",
                             "rate_source": "DEMO-FX", "rate_version": "FX1"}
    assert second["rate"] is None
    scopes = {s["label"]: s for s in first["scopes"]}
    assert scopes["净实收"]["value"] == "850.00"
    assert scopes["贡献利润（ERP 口径）"]["value"] == "530.00"
    assert scopes["结算"]["value"] is None and scopes["结算"]["reasons"]
    table = scopes["贡献利润（Agent 口径）"]["deduction_table"]
    items = {item["field"]: item for item in table["items"]}
    assert items["平台费"]["source"] == "fees原表" and items["折扣"]["source"] == "orders原表"
    assert items["商品成本"]["amount"] == "200.00"
    for field in ("管理费", "头程"):
        assert items[field]["status"] == "未知" and items[field]["amount"] is None
    for s in second["scopes"]:
        if s["label"] in ("净实收", "贡献利润（ERP 口径）"):
            assert s["value"] is None and s["reasons"] and s["deduction_table"] is None
    assert result == report(rows[:11])


@pytest.mark.parametrize(("change", "part"), [
    ({"rate_source": None}, "来源"), ({"rate_version": None}, "版本"),
    ({"rate_date": "2026-11-09"}, "汇率"), ({"direction": "CNY/USD"}, "汇率"),
    ({"rate": None}, "汇率"),
])
def test_missing_historical_rate_excludes_only_cny_cost(rows, change, part):
    rows[10]["values"].update(change)
    result = report(rows)
    first = result["orders"][0]
    assert not first["computed"] and first["contribution_profit"] is None
    assert first["rate"] is None and part in "".join(first["missing"])
    assert result["groups"] == [{
        "currency": "USD", "net_sales": "200.00", "contribution_profit": "80.00",
        "contribution_rate": "40.00%", "computed": 1, "excluded": 1, "partial": True,
    }]
    assert result["skus"][0]["contribution_profit"] is None
    assert result["skus"][0]["contribution_rate"] is None


def test_rate_conflict_never_averages_or_selects_a_source(rows):
    rows.append(dict(rows[10], id=101, values=dict(rows[10]["values"], rate="8")))
    first = report(rows)["orders"][0]
    assert first["rate"] is None and not first["computed"]
    assert {11, 101} <= set(first["refs"]) and "汇率" in "".join(first["missing"])


def test_before_rounding_and_nonpositive_denominator(rows):
    rows[1]["values"]["sku"] = "A-01"
    rows[0]["values"]["sales"] = "1000.004"
    rows[1]["values"]["sales"] = "200.004"
    with localcontext() as context:
        context.prec = 3
        result = report(rows)
    assert [r["contribution_profit"] for r in result["orders"]] == ["300.00", "80.00"]
    for level in ("groups", "skus"):
        group, = result[level]
        assert group["net_sales"] == "1050.01" and group["contribution_profit"] == "380.01"
    for sales in ("0", "-1"):
        rows[0]["values"]["sales"] = "150"
        rows[1]["values"]["sales"] = sales
        result = report(rows)
        for level in ("groups", "orders", "skus"):
            assert all(r["computed"] and r["contribution_rate"] is None for r in result[level])


def test_repeating_fx_terms_cancel_before_rounding_at_half_cent(rows):
    rows[0]["values"].update(sales="1000.005")
    rows[1]["values"].update(sku="A-01")
    rows[2]["values"].update(amount="1")
    rows[6]["values"].update(amount="2", currency="CNY")
    rows[10]["values"].update(rate="3")
    result = report(rows)
    # 1050.005 − 390 − (1/3 + 2/3) = 659.005，不能逐笔截去循环尾数。
    for level in ("groups", "skus"):
        assert result[level][0]["contribution_profit"] == "659.01"


def test_currency_is_never_assumed_or_converted(rows):
    rows[1]["values"].update(currency="EUR", sku="A-01")
    result = report(rows, currency="EUR")
    for level in ("groups", "skus"):
        by_currency = {s["currency"]: s for s in result[level]}
        assert by_currency["USD"]["contribution_profit"] == "300.00"
        assert by_currency["EUR"]["contribution_profit"] is None and by_currency["EUR"]["excluded"] == 1
    assert "USD" in "".join(result["orders"][1]["missing"])
    rows[1]["values"]["currency"] = None
    assert not report(rows)["orders"][1]["computed"]


@pytest.mark.parametrize("change", [
    {"basis": None}, {"scope": "全店"}, {"line_no": "1"}, {"order_no": "unknown"}, {"fee_type": "other"},
])
def test_unallocated_preserves_original_reference(rows, change):
    rows[3]["values"].update(change)
    result = report(rows)
    item, = result["unallocated"]
    assert item["id"] == 4 and item["reason"]
    assert not result["orders"][0]["computed"]
    assert result["groups"][0]["contribution_profit"] == "80.00"


def test_ambiguity_disallows_double_counting_and_using_first_fee(rows):
    rows.append(dict(rows[3], id=98))
    result = report(rows)
    assert {r["id"] for r in result["unallocated"]} == {4, 98}
    assert not result["orders"][0]["computed"]
    rows.append(dict(rows[0], id=99))
    result = report(rows)
    assert result["groups"][0]["excluded"] == 2
    assert result["groups"][0]["contribution_profit"] == "80.00"


@pytest.mark.parametrize("change", [
    {"transaction_date": "2026-10-10"}, {"transaction_date": None}, {"sku": None},
    {"quantity": None}, {"refund": None}, {"line_no": None},
])
def test_incomplete_order_or_expired_date_does_not_become_zero(rows, change):
    rows[0]["values"].update(change)
    first = report(rows)["orders"][0]
    assert not first["computed"] and first["missing"] and first["contribution_profit"] is None


def test_parallel_snapshots_do_not_share_results(rows):
    updated = deepcopy(rows)
    updated[3]["values"]["amount"] = "20"
    barrier = Barrier(2)

    def run(snapshot):
        barrier.wait(timeout=5)
        return report(snapshot)["groups"][0]["contribution_profit"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(run, [rows, updated])) == ["380.00", "480.00"]
