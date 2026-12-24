"""T-305 ACC-229：零建议上限、正缺口取整边界与预算界点不减量。

依据：specs/assets/FR-019.yaml、FR-020.yaml、Q-023、Q-025、ACC-229。
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from replenish_support import (
    make_request,
    standard_rule,
)
from supply.replenish import (
    InventorySnapshot,
    ReplenishmentStatus,
    calculate_replenishment,
)
from supply.route import ApprovalRoute
from supply.stops import StopReason


@pytest.mark.parametrize("local_available", [260, 300])
def test_acc229_local_available_260_or_300_returns_zero_suggestion_normally(
    local_available,
):
    inventory = InventorySnapshot(
        sc_quantity_local_valid=local_available,
        fba=20,
        reserved=8,
        unavailable=5,
        pending_transfer=10,
        pending_inspection=12,
    )
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.OK
    assert result.stopped is False
    assert result.stop_reason is None
    calculation = result.calculation
    assert calculation is not None
    assert calculation.on_hand == local_available
    assert calculation.net_gap == 0
    assert calculation.suggested_qty == 0
    assert calculation.cargo_value_cny == Decimal("0")
    assert result.approval_route is ApprovalRoute.AUTO


@pytest.mark.parametrize(
    ("local_available", "expected_gap", "expected_qty"),
    [(20, 240, 240), (19, 241, 252)],
)
def test_acc229_positive_gaps_round_up_by_carton(
    local_available, expected_gap, expected_qty
):
    inventory = InventorySnapshot(sc_quantity_local_valid=local_available, fba=20)
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.OK
    calculation = result.calculation
    assert calculation is not None
    assert calculation.net_gap == expected_gap
    assert calculation.suggested_qty == expected_qty
    assert calculation.cargo_value_cny == Decimal(expected_qty) * 20


@pytest.mark.parametrize("budget", [Decimal("4800"), 4800, "4800"])
def test_acc229_budget_equal_to_cargo_value_allows_continuation(budget):
    rule = standard_rule(budget=budget)
    result = calculate_replenishment(make_request(rule=rule))

    assert result.status is ReplenishmentStatus.OK
    assert result.stop_reason is None
    assert result.calculation is not None
    assert result.calculation.cargo_value_cny == Decimal("4800")
    assert result.calculation.suggested_qty == 240
    assert result.approval_route is ApprovalRoute.AUTO


def test_acc229_budget_one_cny_short_stops_budget_conflict_without_reduction():
    rule = standard_rule(budget=Decimal("4799"))
    result = calculate_replenishment(make_request(rule=rule))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.BUDGET_CONFLICT
    assert result.stop_reason == "budget_conflict"
    assert result.other_reasons == ()
    assert result.calculation is not None
    assert result.calculation.cargo_value_cny == Decimal("4800")
    # 不擅自减量：建议量保持计算值 240，而不是预算内可买的 239 或 228。
    assert result.calculation.suggested_qty == 240
    assert result.approval_route is None
    assert result.draft_created is False
    assert result.erp_writes == 0
    assert result.message is not None
    assert "4800" in result.message
    assert "4799" in result.message
    assert "不自动减量" in result.message


@pytest.mark.parametrize(
    "bad_unit_cost",
    [None, -1, Decimal("-0.01"), "abc", "NaN", Decimal("Infinity"), 20.0, True],
)
def test_invalid_unit_cost_or_cargo_stops_budget_conflict(bad_unit_cost):
    rule = standard_rule(unit_cost=bad_unit_cost)
    result = calculate_replenishment(make_request(rule=rule))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.BUDGET_CONFLICT
    assert result.message is not None
    assert "货值" in result.message


@pytest.mark.parametrize("bad_budget", [None, -1, Decimal("-1"), "abc", "NaN", True])
def test_invalid_or_missing_budget_stops_budget_conflict(bad_budget):
    rule = standard_rule(budget=bad_budget)
    result = calculate_replenishment(make_request(rule=rule))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.BUDGET_CONFLICT
    assert result.message is not None
    assert "预算" in result.message or "货值" in result.message


def test_review_budget_compares_unrounded_cargo_value():
    from decimal import localcontext

    rule = standard_rule(unit_cost="20.00001", budget="4800")
    with localcontext() as context:
        context.prec = 5
        result = calculate_replenishment(make_request(rule=rule))
    assert result.stop_reason is StopReason.BUDGET_CONFLICT
    assert result.calculation.cargo_value_cny == Decimal("4800.00240")
