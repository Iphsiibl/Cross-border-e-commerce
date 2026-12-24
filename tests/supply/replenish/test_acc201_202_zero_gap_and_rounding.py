"""T-305 ACC-201、ACC-202：零缺口正常边界与 MOQ/箱规取整。

依据：specs/assets/FR-019.yaml、Q-025、Q-024、ACC-201、ACC-202。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from replenish_support import (
    AS_OF,
    IDEMPOTENCY_KEY,
    PLANNER,
    SCOPE,
    SKU,
    UNIT,
    VALID_SUPPLIERS,
    make_request,
    standard_rule,
)
from supply.replenish import (
    InventorySnapshot,
    ReplenishmentStatus,
    SalesWindow,
    calculate_replenishment,
)
from supply.route import ApprovalRoute
from supply.stops import StopReason


def zero_gap_request() -> object:
    """目标库存 100、现存 60、FBA 40、有效在途 0。"""
    window = SalesWindow(30, qty_sold=300, qty_cancelled=0, is_promo=False)
    rule = standard_rule(lead_time_days=5, safety_days=5, moq=50, carton=12)
    inventory = InventorySnapshot(sc_quantity_local_valid=60, fba=40)
    return make_request(
        sales_windows=(window,),
        inventory=inventory,
        shipments=(),
        rule=rule,
    )


def test_acc201_zero_gap_returns_zero_suggestion_and_is_normal():
    result = calculate_replenishment(zero_gap_request())

    assert result.status is ReplenishmentStatus.OK
    assert result.stopped is False
    assert result.stop_reason is None
    assert result.other_reasons == ()
    assert result.message is None
    calculation = result.calculation
    assert calculation is not None
    assert calculation.target_stock == 100
    assert calculation.on_hand == 60
    assert calculation.fba == 40
    assert calculation.effective_transit == 0
    assert calculation.net_gap == 0
    assert calculation.suggested_qty == 0
    assert calculation.cargo_value_cny == Decimal("0")
    assert result.approval_route is ApprovalRoute.AUTO


def test_acc202_gap_10_with_moq_100_and_carton_12_suggests_108():
    """净缺口 10、MOQ 100、箱规 12：ceil(100÷12)×12 = 108。"""
    window = SalesWindow(30, qty_sold=300, qty_cancelled=0, is_promo=False)
    rule = standard_rule(lead_time_days=5, safety_days=5, moq=100, carton=12)
    inventory = InventorySnapshot(sc_quantity_local_valid=90, fba=0)
    request = make_request(
        sales_windows=(window,),
        inventory=inventory,
        shipments=(),
        rule=rule,
    )

    result = calculate_replenishment(request)

    assert result.status is ReplenishmentStatus.OK
    calculation = result.calculation
    assert calculation is not None
    assert calculation.target_stock == 100
    assert calculation.net_gap == 10
    assert calculation.suggested_qty == 108
    assert calculation.cargo_value_cny == Decimal("2160")


def test_acc202_gap_230_with_moq_50_and_carton_12_suggests_240():
    result = calculate_replenishment(make_request())

    assert result.status is ReplenishmentStatus.OK
    calculation = result.calculation
    assert calculation is not None
    assert calculation.net_gap == 230
    assert calculation.suggested_qty == 240
    assert result.approval_route is ApprovalRoute.AUTO
