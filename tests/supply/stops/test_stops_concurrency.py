"""T-303 并发：只读停止检测并发调用结果一致，且不改写草稿状态。

依据：specs/assets/FR-020.yaml（停止不产生草稿、PO 或 ERP 写入）、
AGENTS.md（共享状态并发验证）、ACC-012、ACC-206、ACC-210 的状态边界。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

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
    valid_stop_input,
)
from supply.stops import StopStatus, detect_stops


def test_concurrent_six_stop_checks_have_no_cross_talk():
    store = new_draft_store()
    existing = create_existing_draft(store, quantity=240)
    cases = [
        ("missing_sales", missing_sales_input()),
        ("negative_inventory", negative_inventory_input()),
        ("invalid_carton", invalid_carton_input()),
        ("budget_conflict", budget_conflict_input()),
        ("idempotency_conflict", idempotency_conflict_input(existing)),
        ("no_compliant_supplier", no_compliant_supplier_input()),
    ]
    workers = 12
    barrier = Barrier(workers)

    def run(index: int):
        expected, payload = cases[index % len(cases)]
        barrier.wait(timeout=5)
        result = detect_stops(payload)
        return index % len(cases), expected, result

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outputs = list(pool.map(run, range(workers)))

    for case_index, expected, result in outputs:
        assert result.status is StopStatus.STOPPED
        assert result.stop_reason == expected
        assert result.other_reasons == ()
        assert result.stop_reason == cases[case_index][0]

    # 全程没有任何草稿新增或修改。
    assert store.count(identity=PLANNER) == 1
    assert store.get(existing.draft_id, identity=PLANNER) == existing


def test_concurrent_same_existing_draft_conflict_and_normal_mixed():
    store = new_draft_store()
    existing = create_existing_draft(store, quantity=240)
    barrier = Barrier(10)

    def run(quantity: int):
        payload = valid_stop_input(
            suggested_qty=quantity,
            existing_draft=existing,
            cargo_value_cny=Decimal("4800"),
        )
        barrier.wait(timeout=5)
        return quantity, detect_stops(payload)

    quantities = [230, 240, 230, 240, 230, 240, 230, 240, 230, 240]
    with ThreadPoolExecutor(max_workers=10) as pool:
        outputs = list(pool.map(run, quantities))

    for quantity, result in outputs:
        if quantity == 240:
            assert result.status is StopStatus.OK
            assert result.stop_reason is None
        else:
            assert result.status is StopStatus.STOPPED
            assert result.stop_reason == "idempotency_conflict"
            assert "240" in result.message and "230" in result.message

    assert store.count(identity=PLANNER) == 1
    assert store.get(existing.draft_id, identity=PLANNER) == existing


def test_concurrent_budget_conflict_never_reduces_quantity():
    payload_template = dict(
        cargo_value_cny=Decimal("600000"),
        budget_cny=Decimal("500000"),
        suggested_qty=240,
    )
    barrier = Barrier(8)

    def run(_: int):
        barrier.wait(timeout=5)
        return detect_stops(valid_stop_input(**payload_template))

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(run, range(8)))

    for result in results:
        assert result.stop_reason == "budget_conflict"
        assert result.suggested_qty == 240
        assert "200" not in result.message
