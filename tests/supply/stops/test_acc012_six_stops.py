"""T-303 ACC-012：六类停止原因逐类可触发，且六类均无草稿、PO 或 ERP 写入。

依据：specs/assets/FR-020.yaml、specs/index.yaml T-303、
S-001 §8.2.2 FR-020（L1157-1177）、§9.2.3（L2660-2671）、
Q-024（D-003，六类取代八类金样）。
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from stop_support import (
    PLANNER,
    budget_conflict_input,
    create_existing_draft,
    idempotency_conflict_input,
    invalid_carton_input,
    missing_sales_input,
    negative_inventory_input,
    new_draft_store,
    no_compliant_supplier_input,
)
from supply.stops import StopStatus, detect_stops

FORBIDDEN_WRITE_ATTRS = ("draft", "draft_id", "po_id", "purchase_order", "erp_receipt")


def assert_no_write_handles(result: object) -> None:
    """停止结果只包含停止信息，不携带草稿、PO 或 ERP 回执句柄。"""
    for attr in FORBIDDEN_WRITE_ATTRS:
        assert not hasattr(result, attr), f"停止结果不应包含写入字段 {attr}"


def test_acc012_missing_sales_stops_with_code_and_no_writes():
    store = new_draft_store()
    assert store.count(identity=PLANNER) == 0

    result = detect_stops(missing_sales_input())

    assert result.stopped is True
    assert result.status is StopStatus.STOPPED
    assert result.stop_reason == "missing_sales"
    assert result.other_reasons == ()
    assert store.count(identity=PLANNER) == 0
    assert_no_write_handles(result)


def test_acc012_negative_inventory_stops_with_code_and_no_writes():
    store = new_draft_store()

    result = detect_stops(negative_inventory_input())

    assert result.stopped is True
    assert result.status is StopStatus.STOPPED
    assert result.stop_reason == "negative_inventory"
    assert result.other_reasons == ()
    assert store.count(identity=PLANNER) == 0
    assert_no_write_handles(result)


def test_acc012_invalid_carton_stops_with_code_and_no_writes():
    store = new_draft_store()

    result = detect_stops(invalid_carton_input())

    assert result.stopped is True
    assert result.status is StopStatus.STOPPED
    assert result.stop_reason == "invalid_carton"
    assert result.other_reasons == ()
    assert store.count(identity=PLANNER) == 0
    assert_no_write_handles(result)


def test_acc012_budget_conflict_stops_with_code_and_no_writes():
    store = new_draft_store()

    result = detect_stops(budget_conflict_input())

    assert result.stopped is True
    assert result.status is StopStatus.STOPPED
    assert result.stop_reason == "budget_conflict"
    assert result.other_reasons == ()
    assert store.count(identity=PLANNER) == 0
    assert_no_write_handles(result)


def test_acc012_idempotency_conflict_stops_with_code_and_keeps_existing_draft():
    store = new_draft_store()
    existing = create_existing_draft(store, quantity=240)
    assert store.count(identity=PLANNER) == 1

    result = detect_stops(idempotency_conflict_input(existing))

    assert result.stopped is True
    assert result.status is StopStatus.STOPPED
    assert result.stop_reason == "idempotency_conflict"
    assert result.other_reasons == ()
    # 停止不新增草稿，也不修改已有草稿。
    assert store.count(identity=PLANNER) == 1
    assert store.get(existing.draft_id, identity=PLANNER) == existing
    assert_no_write_handles(result)


def test_acc012_no_compliant_supplier_stops_with_code_and_no_writes():
    store = new_draft_store()

    result = detect_stops(no_compliant_supplier_input())

    assert result.stopped is True
    assert result.status is StopStatus.STOPPED
    assert result.stop_reason == "no_compliant_supplier"
    assert result.other_reasons == ()
    assert store.count(identity=PLANNER) == 0
    assert_no_write_handles(result)


@pytest.mark.parametrize(
    ("reason", "factory"),
    [
        ("missing_sales", missing_sales_input),
        ("negative_inventory", negative_inventory_input),
        ("invalid_carton", invalid_carton_input),
        ("budget_conflict", budget_conflict_input),
        ("no_compliant_supplier", no_compliant_supplier_input),
    ],
)
def test_acc012_five_non_idempotency_groups_have_no_draft_po_or_erp_write(reason, factory):
    """无需已有草稿的五组：停止前后草稿数为 0，结果不含任何写入句柄。"""
    store = new_draft_store()
    before = store.count(identity=PLANNER)

    result = detect_stops(factory())

    assert result.stop_reason == reason
    assert before == 0
    assert store.count(identity=PLANNER) == 0
    assert_no_write_handles(result)


def test_acc012_six_groups_in_sequence_return_expected_reasons():
    """依次执行六组输入，逐一核对停止代码，且仅幂等组保留原有一份草稿。"""
    store = new_draft_store()
    existing = create_existing_draft(store, quantity=240)

    cases = [
        (missing_sales_input(), "missing_sales"),
        (negative_inventory_input(), "negative_inventory"),
        (invalid_carton_input(), "invalid_carton"),
        (budget_conflict_input(), "budget_conflict"),
        (idempotency_conflict_input(existing), "idempotency_conflict"),
        (no_compliant_supplier_input(), "no_compliant_supplier"),
    ]
    results = [detect_stops(case) for case, _ in cases]

    assert [result.stop_reason for result in results] == [
        expected for _, expected in cases
    ]
    assert all(result.status is StopStatus.STOPPED for result in results)
    assert store.count(identity=PLANNER) == 1
    assert store.get(existing.draft_id, identity=PLANNER) == existing


def test_acc012_budget_boundary_value_is_decimal_not_float():
    """货值与预算以 Decimal 原值比较，600000 > 500000 停止且不回写输入。"""
    payload = budget_conflict_input()
    assert payload.cargo_value_cny == Decimal("600000")
    assert payload.budget_cny == Decimal("500000")

    result = detect_stops(payload)

    assert result.stop_reason == "budget_conflict"
    assert result.suggested_qty == 240
