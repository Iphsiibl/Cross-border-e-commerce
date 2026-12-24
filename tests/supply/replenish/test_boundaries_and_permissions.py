"""T-305 边界、权限、幂等与在途集成：T-303/T-310/T-304 在补货边界的衔接。

依据：specs/assets/FR-019.yaml、FR-020.yaml、FR-021.yaml、FR-023.yaml、
Q-013、Q-025、Q-038、Q-042、Q-043、ACC-230。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from access.scope import PermissionDenied
from replenish_support import (
    AS_OF,
    BUYER,
    IDEMPOTENCY_KEY,
    PLANNER,
    SCOPE,
    SKU,
    VIEWER,
    aligned_reference,
    assert_standard_calculation,
    make_request,
    new_draft_store,
    standard_erp_registry,
    standard_inventory,
    standard_rule,
    standard_shipments,
)
from supply.replenish import (
    InventorySnapshot,
    ReplenishmentInputError,
    ReplenishmentStatus,
    calculate_replenishment,
)
from supply.route import ApprovalRoute
from supply.stops import StopReason
from supply.transit import Shipment, ShipmentConflictError, TransitInputError


# ---------------------------------------------------------------------------
# 受控身份与店仓读取授权
# ---------------------------------------------------------------------------


def test_planner_buyer_and_viewer_can_run_read_only_calculation():
    for identity in (PLANNER, BUYER, VIEWER):
        result = calculate_replenishment(make_request(identity=identity))
        assert_standard_calculation(result)


@pytest.mark.parametrize("identity", [None, object(), "planner", {"role": "planner"}])
def test_missing_or_forged_identity_is_denied_without_calculation(identity):
    with pytest.raises(PermissionDenied):
        calculate_replenishment(make_request(identity=identity))


def test_scope_outside_identity_is_denied_even_without_erp_reference():
    request = make_request(
        identity=VIEWER,
        scope="store-C",
        erp_reference=None,
    )
    with pytest.raises(PermissionDenied):
        calculate_replenishment(request)


# ---------------------------------------------------------------------------
# 结构输入校验（不臆造数值）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"sku": ""},
        {"sku": "   "},
        {"sku": None},
        {"unit": ""},
        {"unit": None},
        {"idempotency_key": ""},
        {"idempotency_key": "   "},
        {"idempotency_key": None},
        {"as_of": None},
        {"as_of": datetime(2026, 9, 16, 0, 0)},
        {"as_of": "2026-09-16"},
        {"scope": ""},
        {"scope": None},
        {"scope": ("store-A", "W1")},
    ],
)
def test_invalid_structural_fields_raise_input_error(overrides):
    with pytest.raises(ReplenishmentInputError):
        calculate_replenishment(make_request(**overrides))


@pytest.mark.parametrize(
    "rule_overrides",
    [
        {"lead_time_days": None},
        {"lead_time_days": -1},
        {"lead_time_days": True},
        {"lead_time_days": 1.5},
        {"safety_days": None},
        {"safety_days": -1},
        {"safety_days": False},
        {"moq": None},
        {"moq": -1},
        {"moq": True},
        {"moq": 1.5},
    ],
)
def test_invalid_lead_time_safety_or_moq_raises_input_error(rule_overrides):
    rule = standard_rule(**rule_overrides)
    with pytest.raises(ReplenishmentInputError):
        calculate_replenishment(make_request(rule=rule))


@pytest.mark.parametrize("bad_rule", [None, object(), {"carton": 12}])
def test_malformed_rule_object_raises_input_error(bad_rule):
    with pytest.raises(ReplenishmentInputError):
        calculate_replenishment(make_request(rule=bad_rule))


@pytest.mark.parametrize("bad_inventory", [None, object(), {"fba": 20}])
def test_malformed_inventory_object_stops_negative_inventory(bad_inventory):
    result = calculate_replenishment(make_request(inventory=bad_inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.calculation is None


@pytest.mark.parametrize("bad_carton", [None, 0, -1, True, 1.5, "12"])
def test_invalid_carton_stops_before_rounding(bad_carton):
    rule = standard_rule(carton=bad_carton)
    result = calculate_replenishment(make_request(rule=rule))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.INVALID_CARTON
    assert result.stop_reason == "invalid_carton"
    assert result.calculation is None
    assert result.message is not None
    assert "箱规" in result.message
    assert result.draft_created is False


def test_carton_one_rounds_up_without_change():
    rule = standard_rule(carton=1, moq=50)
    result = calculate_replenishment(make_request(rule=rule))

    assert result.status is ReplenishmentStatus.OK
    assert result.calculation is not None
    assert result.calculation.suggested_qty == 230


# ---------------------------------------------------------------------------
# 供应商合规与幂等衔接
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("candidates", [None, (), [], "SUP-A"])
def test_missing_or_non_compliant_suppliers_stop_no_compliant_supplier(candidates):
    result = calculate_replenishment(
        make_request(candidate_suppliers=candidates)
    )

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NO_COMPLIANT_SUPPLIER
    assert result.calculation is not None
    assert result.calculation.suggested_qty == 240
    assert result.approval_route is None
    assert result.draft_created is False
    assert result.message is not None
    assert "供应商" in result.message


def test_same_key_same_quantity_existing_draft_does_not_stop():
    store = new_draft_store()
    created = store.submit(
        PLANNER,
        idempotency_key=IDEMPOTENCY_KEY,
        quantity=240,
        sku=SKU,
        observation_date=AS_OF,
        scope=SCOPE,
    )
    assert created.draft is not None

    result = calculate_replenishment(
        make_request(existing_draft=created.draft)
    )

    assert result.status is ReplenishmentStatus.OK
    assert result.stop_reason is None
    assert store.count(identity=PLANNER) == 1


def test_same_key_different_quantity_existing_draft_stops_idempotency_conflict():
    store = new_draft_store()
    created = store.submit(
        PLANNER,
        idempotency_key=IDEMPOTENCY_KEY,
        quantity=230,
        sku=SKU,
        observation_date=AS_OF,
        scope=SCOPE,
    )
    assert created.draft is not None

    result = calculate_replenishment(
        make_request(existing_draft=created.draft)
    )

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.IDEMPOTENCY_CONFLICT
    assert result.stop_reason == "idempotency_conflict"
    assert result.calculation is not None
    assert result.calculation.suggested_qty == 240
    assert result.approval_route is None
    assert result.message is not None
    assert "230" in result.message and "240" in result.message
    assert result.draft_created is False
    # 计算只读：不新增也不修改草稿。
    assert store.count(identity=PLANNER) == 1


def test_same_key_different_sku_existing_draft_stops_idempotency_conflict():
    store = new_draft_store()
    created = store.submit(
        PLANNER,
        idempotency_key=IDEMPOTENCY_KEY,
        quantity=240,
        sku=SKU,
        observation_date=AS_OF,
        scope=SCOPE,
    )
    assert created.draft is not None

    result = calculate_replenishment(
        make_request(existing_draft=created.draft, sku="OTHER-SKU")
    )

    assert result.stop_reason is StopReason.IDEMPOTENCY_CONFLICT
    assert result.status is ReplenishmentStatus.STOPPED


# ---------------------------------------------------------------------------
# 在途集成（T-310）与 T-305 边界契约
# ---------------------------------------------------------------------------


def test_shipping_rows_for_other_sku_and_scope_are_not_deducted():
    shipments = (
        *standard_shipments(),
        Shipment("S9", "OTHER-SKU", SCOPE, 50, date(2026, 9, 20), True),
        Shipment("S10", SKU, "store-B", 60, date(2026, 9, 20), True),
    )
    result = calculate_replenishment(make_request(shipments=shipments))

    assert result.status is ReplenishmentStatus.OK
    assert result.calculation is not None
    assert result.calculation.effective_transit == 20
    assert result.calculation.net_gap == 230


def test_conflicting_shipment_rows_stop_via_t310_conflict():
    conflicting = (
        Shipment("S1", SKU, SCOPE, 12, date(2026, 9, 24), True),
        Shipment("S1", SKU, SCOPE, 13, date(2026, 9, 24), True),
    )
    with pytest.raises(ShipmentConflictError) as excinfo:
        calculate_replenishment(make_request(shipments=conflicting))
    assert "S1" in str(excinfo.value)
    assert "冲突" in str(excinfo.value)


def test_aggregate_transit_without_details_is_rejected_by_t310():
    with pytest.raises(TransitInputError):
        calculate_replenishment(make_request(shipments={"transit_total": 20}))
    with pytest.raises(TransitInputError):
        calculate_replenishment(make_request(shipments=None))


def test_t305_boundary_passes_remaining_qty_unchanged_and_zero_remaining_deducts_nothing():
    """契约边界：Shipment.qty 语义为尚未计入现货的剩余量。

    T-305 仅把与 SKU、范围匹配的货件明细原样交给 T-310，不做任何二次抵扣：
    剩余量为 0 的货件抵扣 0，on_hand 不被修改。
    已计入现货部分的可信度由上游调用方按 FR-021 传入剩余量，T-305 无法从
    汇总库存反查货件已入库部分（见剩余风险）。
    """
    shipments = (
        Shipment("S1", SKU, SCOPE, 0, date(2026, 9, 24), True),
    )
    result = calculate_replenishment(make_request(shipments=shipments))

    assert result.status is ReplenishmentStatus.OK
    assert result.calculation is not None
    assert result.calculation.on_hand == 30
    assert result.calculation.fba == 20
    assert result.calculation.effective_transit == 0
    assert result.calculation.net_gap == 250
    assert result.calculation.suggested_qty == 252


def test_reserved_and_unavailable_values_do_not_change_net_gap():
    inventory_a = standard_inventory(reserved=0, unavailable=0)
    inventory_b = standard_inventory(reserved=800, unavailable=500)
    first = calculate_replenishment(make_request(inventory=inventory_a))
    second = calculate_replenishment(make_request(inventory=inventory_b))

    assert first.calculation is not None and second.calculation is not None
    assert first.calculation.on_hand == second.calculation.on_hand == 30
    assert first.calculation.net_gap == second.calculation.net_gap == 230


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("fba", -1),
        ("reserved", -1),
        ("reserved", True),
        ("unavailable", -1),
        ("pending_transfer", -1),
        ("pending_inspection", "12"),
        ("snapshot_at", "2026-09-15"),
    ],
)
def test_invalid_inventory_metadata_stops_negative_inventory(field, bad_value):
    overrides = {field: bad_value}
    inventory = standard_inventory(**overrides)
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.calculation is None


def test_erp_comparison_after_budget_conflict_is_not_generated():
    rule = standard_rule(budget=Decimal("4799"))
    result = calculate_replenishment(
        make_request(
            rule=rule,
            erp_reference=aligned_reference(),
            erp_registry=standard_erp_registry(),
        )
    )

    assert result.stop_reason is StopReason.BUDGET_CONFLICT
    assert result.erp_comparison is None
    assert result.review_required is False


def test_erp_registry_not_required_without_erp_reference():
    result = calculate_replenishment(make_request(erp_registry=None, erp_reference=None))
    assert result.status is ReplenishmentStatus.OK
    assert result.approval_route is ApprovalRoute.AUTO
