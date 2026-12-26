"""ACC-593 同一批授权明细可用于预检、使用前和定时检查，检查过程无持久化。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import sys

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from apps.platform.imports.preview import Scope, preview
from apps.platform.imports.samples import FIELDS, sample_file

PERIOD = "2026-11"


def scan(rows, period=PERIOD):
    from apps.platform.imports.quality.checks import check

    return check(rows, period=period)


def sample(fmt="csv"):
    records = []
    for kind in FIELDS:
        items = preview(sample_file(kind, fmt), fmt, kind=kind, period=PERIOD, source="合成样例 A",
                        scope=Scope("DEMO", "US-01", True), sheet=kind if fmt == "xlsx" else None)
        records.extend(dict(kind=kind, source="合成样例 A", record_id=row.values["record_id"],
                            values=row.values, status=row.status, errors=row.errors, missing=row.missing)
                       for row in items.rows)
    return records


def find(rows, rid):
    return next(row for row in rows if row["record_id"] == rid)


def keys(rows):
    return {(item["type"], item["record_id"], item["field"]) for item in scan(rows)}


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "json"])
def test_593_synthetic_period_reports_only_missing_rate_evidence(fmt):
    rows = sample(fmt)
    assert len(rows) == 19
    report = scan(rows)
    assert all(set(i) == {"type", "record_id", "kind", "field", "detail"} and i["detail"] for i in report)
    assert [(i["type"], i["record_id"], i["field"]) for i in report] == [
        ("missing", "P3", "rate_version"), ("missing", "S3", "rate_version"),
    ]
    assert scan([]) == []


def test_593_scan_is_readonly_and_parallel_five_categories():
    rows = sample()
    rows.append(deepcopy(find(rows, "S1")))
    find(rows, "O1-001")["values"].update(sku=" ", transaction_date="2026-10-31")
    find(rows, "S2")["values"]["amount"] = "-90"
    find(rows, "O2-cost")["values"]["line_no"] = "1"
    before = deepcopy(rows)
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(scan, [rows, rows])
    assert first == second and rows == before
    assert {i["type"] for i in first} == {"missing", "abnormal", "unlinked", "expired", "duplicate"}
    assert {("missing", "O1-001", "sku"), ("expired", "O1-001", "transaction_date"),
            ("duplicate", "S1", "record_id"), ("abnormal", "S2", "amount"),
            ("unlinked", "O2-cost", "line_no")} <= keys(rows)


def test_593_duplicate_uses_source_shop_kind_stable_id_and_normalized_money():
    rows = sample()
    fee = find(rows, "O1-cost")
    extra = deepcopy(fee)
    extra["values"]["amount"] = "1400.000"
    rows.append(extra)
    assert ("duplicate", "O1-cost", "record_id") in keys(rows)
    extra["values"]["amount"] = "1500"
    assert ("duplicate", "O1-cost", "record_id") not in keys(rows)
    assert ("abnormal", "O1-cost", "record_id") in keys(rows)
    extra["source"] = "ERP"
    assert not any(k[0] == "duplicate" for k in keys(rows))
    extra["values"]["shop"] = "US-02"
    assert ("unlinked", "O1-cost", "line_no") in keys(rows)
    assert ("duplicate", "O1-cost", "record_id") not in keys(rows)


@pytest.mark.parametrize("rid,field,value", [
    ("S2", "amount", "NaN"), ("S2", "sign_semantics", "不清楚"),
    ("O1-001", "sales", 0.1), ("O1-001", "transaction_date", "2026-11-31"),
    ("P3", "expected_amount", "100"), ("S2", "currency", "usd"),
    ("FX1", "rate", "0"), ("FX1", "direction", "CNY/USD"),
])
def test_593_invalid_standard_values_are_not_repaired(rid, field, value):
    rows = sample()
    find(rows, rid)["values"][field] = value
    assert ("abnormal", rid, field) in keys(rows)
    assert find(rows, rid)["values"][field] == value


def test_593_expiry_uses_applicable_period_not_original_refund_period_or_wall_clock():
    rows = sample()
    find(rows, "S3")["values"]["original_period"] = "2026-10"
    assert not any(k[0] == "expired" for k in keys(rows))
    find(rows, "P2")["values"]["period"] = "2026-10"
    find(rows, "FX1")["values"]["rate_date"] = "2026-10-31"
    assert {("expired", "P2", "period"), ("expired", "FX1", "rate_date"),
            ("unlinked", "O1-cost", "rate_date")} <= keys(rows)
    with pytest.raises(ValueError):
        scan(rows, "2026-13")


def test_593_conflicting_rates_have_no_automatic_winner():
    rows = sample()
    other = deepcopy(find(rows, "FX1"))
    other["record_id"] = "FX2"
    other["values"].update(record_id="FX2", rate="7.0001")
    rows.append(other)
    assert {("abnormal", "FX1", "rate"), ("abnormal", "FX2", "rate")} <= keys(rows)
    assert find(rows, "FX1")["values"]["rate"] == "7"


def test_593_missing_or_ambiguous_counterparts_do_not_pair_on_order_number():
    rows = sample()
    find(rows, "S2")["values"]["detail_id"] = "L1"
    bad = {rid for issue, rid, _ in keys(rows) if issue == "unlinked"}
    assert bad == {"S1", "S2", "P1", "P2"}
    find(rows, "S2")["values"].update(detail_id="L2", currency="EUR")
    bad = {rid for issue, rid, _ in keys(rows) if issue == "unlinked"}
    assert bad == {"S2", "P2"}


def test_593_preview_flags_are_retained_without_echoing_raw_input():
    rows = sample()
    find(rows, "S1").update(status="duplicate")
    find(rows, "O1-001").update(status="error", errors=["未知列 private-raw-value"], missing=["sku"])
    find(rows, "O2-001").update(status="conflict")
    report = scan(rows)
    assert "private-raw-value" not in repr(report)
    assert ("duplicate", "S1", "record_id") in keys(rows)
    assert ("missing", "O1-001", "sku") in keys(rows)
    assert {i["record_id"] for i in report if i["type"] == "abnormal"} >= {"O1-001", "O2-001"}


def test_593_linked_copies_do_not_make_an_order_line_ambiguous():
    rows = sample()
    linked = deepcopy(find(rows, "O1-001"))
    linked.update(source="已核对的另一来源", status="linked")
    assert scan([*rows, linked]) == scan(rows)


def test_593_conflicting_candidate_does_not_replace_first_seen_content():
    rows = sample()
    original = find(rows, "O1-cost")
    changed = deepcopy(original)
    changed["values"]["amount"] = "1410"
    result = keys([*rows, changed, deepcopy(original)])
    assert ("duplicate", "O1-cost", "record_id") in result
    assert ("abnormal", "O1-cost", "record_id") in result


def test_593_incomplete_historical_rate_does_not_supply_cny_conversion():
    rows = sample()
    find(rows, "FX1")["values"]["rate_source"] = ""
    problems = keys(rows)
    assert ("missing", "FX1", "rate_source") in problems
    assert ("unlinked", "O1-cost", "rate_date") in problems
    assert not any(kind == "unlinked" and rid == "O2-cost" for kind, rid, _ in problems)
