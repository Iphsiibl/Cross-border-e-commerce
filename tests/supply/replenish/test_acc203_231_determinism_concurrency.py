"""T-305 ACC-203、ACC-231：确定性复算、零模型调用与五次并发只读一致。

依据：specs/assets/FR-019.yaml、FR-020.yaml、ACC-203、ACC-231、
Q-042（D-005）、C-07。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from replenish_support import (
    assert_standard_calculation,
    make_request,
    standard_inventory,
    standard_rule,
    standard_shipments,
    standard_windows,
)
from supply.replenish import InventorySnapshot, calculate_replenishment


def test_acc203_two_sequential_calculations_are_identical_and_call_no_model():
    request = make_request()

    first = calculate_replenishment(request)
    second = calculate_replenishment(request)

    assert first == second
    assert first.model_calls == 0
    assert second.model_calls == 0
    assert first.draft_created is False
    assert second.draft_created is False
    assert_standard_calculation(first)


def test_acc203_five_concurrent_identical_calculations_agree():
    request = make_request()
    workers = 5
    barrier = Barrier(workers)

    def run() -> object:
        barrier.wait(timeout=5)
        return calculate_replenishment(request)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: run(), range(workers)))

    assert all(result == results[0] for result in results)
    assert_standard_calculation(results[0])
    assert all(result.model_calls == 0 for result in results)


def test_acc231_five_concurrent_standard_runs_have_zero_side_effects():
    request = make_request()
    windows_snapshot = standard_windows()
    shipments_snapshot = standard_shipments()
    workers = 5
    barrier = Barrier(workers)

    def run() -> object:
        barrier.wait(timeout=5)
        return calculate_replenishment(request)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: run(), range(workers)))

    for result in results:
        assert_standard_calculation(result)
        assert result.model_calls == 0
        assert result.draft_created is False
        assert result.erp_writes == 0
    assert all(result == results[0] for result in results)
    # 只读计算不修改输入。
    assert request.sales_windows == windows_snapshot
    assert request.shipments == shipments_snapshot


def test_concurrent_different_requests_do_not_share_calculation_context():
    """并发发起标准算例与零缺口算例，互不污染结果。"""
    standard = make_request()
    zero_request = make_request(
        inventory=InventorySnapshot(sc_quantity_local_valid=260, fba=20),
    )
    workers = 6
    barrier = Barrier(workers)

    def run(job: int) -> tuple[int, object]:
        barrier.wait(timeout=5)
        request = standard if job % 2 == 0 else zero_request
        return job, calculate_replenishment(request)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(run, range(workers)))

    for job, result in outcomes:
        if job % 2 == 0:
            assert_standard_calculation(result)
            assert result.calculation is not None
            assert result.calculation.net_gap == 230
            assert result.calculation.suggested_qty == 240
        else:
            assert result.calculation is not None
            assert result.calculation.net_gap == 0
            assert result.calculation.suggested_qty == 0
            assert result.calculation.cargo_value_cny == 0
