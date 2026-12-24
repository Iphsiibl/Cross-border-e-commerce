"""T-305 ACC-011：按 V1.0 合成算例复算并标注 auto（不授予采购执行权）。

依据：specs/assets/FR-019.yaml、specs/index.yaml T-305、
Q-025、Q-037、Q-038、Q-039（D-004）、Q-042（D-005）。
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

from replenish_support import assert_standard_calculation, make_request
from supply.replenish import ReplenishmentStatus, calculate_replenishment
from supply.route import ROUTE_POLICY_VERSION, ApprovalRoute


def test_acc011_standard_example_returns_all_intermediate_and_final_values():
    result = calculate_replenishment(make_request())

    assert_standard_calculation(result)
    assert result.status is ReplenishmentStatus.OK
    calculation = result.calculation
    assert calculation is not None
    assert calculation.daily_avg == Fraction(20, 1)
    assert calculation.target_stock == Fraction(300, 1)
    assert calculation.net_gap == Fraction(230, 1)
    assert calculation.cargo_value_cny == Decimal("4800")
    assert calculation.sales_basis == "gross_minus_cancelled"


def test_acc011_approval_route_is_auto_and_does_not_grant_purchase_execution():
    result = calculate_replenishment(make_request())

    assert result.approval_route is ApprovalRoute.AUTO
    assert result.approval_route == "auto"
    assert result.approval_policy_version == ROUTE_POLICY_VERSION
    assert result.purchase_execution_granted is False
    assert result.draft_created is False
    assert result.erp_writes == 0
    assert result.model_calls == 0


def test_acc011_inventory_excluded_items_are_listed_but_not_deducted():
    result = calculate_replenishment(make_request())

    assert result.inventory is not None
    assert result.inventory.on_hand == 30
    assert result.inventory.fba == 20
    assert result.inventory.excluded_reserved == 8
    assert result.inventory.excluded_unavailable == 5
    assert result.inventory.pending_transfer == 10
    assert result.inventory.pending_inspection == 12
    assert result.calculation is not None
    # 预留、不可用、待调仓、待检均不参与抵扣。
    assert result.calculation.on_hand + result.calculation.fba == 50
    assert result.calculation.effective_transit == 20
    assert result.calculation.net_gap == 230
