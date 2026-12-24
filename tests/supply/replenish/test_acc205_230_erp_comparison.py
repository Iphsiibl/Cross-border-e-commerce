"""T-305 ACC-205、ACC-230：ERP 建议量对照、无法对齐与受保护读取拒绝。

依据：specs/assets/FR-019.yaml、FR-036.yaml、Q-037、Q-038、ACC-205、ACC-230。
"""

from __future__ import annotations

from datetime import date

import pytest

from access.scope import ErpAuthorization, ErpRegistry, MissingErpMapping, PermissionDenied
from replenish_support import (
    PLANNER,
    SCOPE,
    SKU,
    aligned_reference,
    assert_standard_calculation,
    make_request,
)
from supply.replenish import (
    ErpComparisonStatus,
    ReplenishmentStatus,
    calculate_replenishment,
)


# ---------------------------------------------------------------------------
# ACC-205
# ---------------------------------------------------------------------------


def test_acc205_erp_260_keeps_both_quantities_and_marks_review():
    result = calculate_replenishment(
        make_request(
            erp_reference=aligned_reference(quantity_sug_purchase=260)
        )
    )

    assert result.status is ReplenishmentStatus.OK
    assert_standard_calculation(result)
    comparison = result.erp_comparison
    assert comparison is not None
    assert comparison.status is ErpComparisonStatus.QUANTITY_DIFF
    assert comparison.label == "数量差异"
    assert comparison.agent_qty == 240
    assert comparison.erp_qty == 260
    assert comparison.review_required is True
    assert result.review_required is True
    assert "240" in comparison.message
    assert "260" in comparison.message
    assert "待计划员复核" in comparison.message
    assert result.draft_created is False
    assert result.erp_writes == 0
    assert result.purchase_execution_granted is False


def test_acc205_incomparable_inventory_scope_keeps_both_suggestions():
    reference = aligned_reference(inventory_scope="local_only", quantity_sug_purchase=260)
    result = calculate_replenishment(make_request(erp_reference=reference))

    assert result.status is ReplenishmentStatus.OK
    comparison = result.erp_comparison
    assert comparison is not None
    assert comparison.status is ErpComparisonStatus.NOT_COMPARABLE
    assert comparison.label == "不可比"
    assert comparison.agent_qty == 240
    assert comparison.erp_qty == 260
    assert comparison.review_required is True
    assert result.review_required is True
    assert "库存范围" in comparison.message
    assert "待计划员复核" in comparison.message
    assert result.draft_created is False


# ---------------------------------------------------------------------------
# ACC-230
# ---------------------------------------------------------------------------


def test_acc230_without_erp_reference_outputs_normally():
    result = calculate_replenishment(make_request(erp_reference=None))

    assert result.status is ReplenishmentStatus.OK
    assert result.erp_comparison is None
    assert result.review_required is False
    assert_standard_calculation(result)


def test_acc230_erp_same_240_marks_consistent():
    result = calculate_replenishment(
        make_request(erp_reference=aligned_reference(quantity_sug_purchase=240))
    )

    comparison = result.erp_comparison
    assert comparison is not None
    assert comparison.status is ErpComparisonStatus.CONSISTENT
    assert comparison.label == "一致"
    assert comparison.agent_qty == 240
    assert comparison.erp_qty == 240
    assert comparison.review_required is False
    assert result.review_required is False
    assert "一致" in comparison.message


def test_acc230_erp_zero_against_positive_marks_direction_difference():
    result = calculate_replenishment(
        make_request(erp_reference=aligned_reference(quantity_sug_purchase=0))
    )

    comparison = result.erp_comparison
    assert comparison is not None
    assert comparison.status is ErpComparisonStatus.DIRECTION_DIFF
    assert comparison.label == "方向差异"
    assert comparison.agent_qty == 240
    assert comparison.erp_qty == 0
    assert comparison.review_required is True
    assert result.review_required is True
    assert "方向差异" in comparison.message
    assert "待计划员复核" in comparison.message
    assert result.draft_created is False


def test_acc230_erp_241_marks_quantity_difference_without_tolerance():
    result = calculate_replenishment(
        make_request(erp_reference=aligned_reference(quantity_sug_purchase=241))
    )

    comparison = result.erp_comparison
    assert comparison is not None
    assert comparison.status is ErpComparisonStatus.QUANTITY_DIFF
    assert comparison.label == "数量差异"
    assert comparison.agent_qty == 240
    assert comparison.erp_qty == 241
    assert comparison.review_required is True
    assert "待计划员复核" in comparison.message
    assert result.draft_created is False


def test_acc230_erp_different_window_data_marks_incomparable():
    reference = aligned_reference(window_days=14, quantity_sug_purchase=250)
    result = calculate_replenishment(make_request(erp_reference=reference))

    comparison = result.erp_comparison
    assert comparison is not None
    assert comparison.status is ErpComparisonStatus.NOT_COMPARABLE
    assert comparison.label == "不可比"
    assert comparison.agent_qty == 240
    assert comparison.erp_qty == 250
    assert comparison.review_required is True
    assert "窗口" in comparison.message
    assert "待计划员复核" in comparison.message
    assert result.draft_created is False


@pytest.mark.parametrize(
    ("field", "value", "reason_fragment"),
    [
        ("store", "store-B", "店铺"),
        ("sku", "OTHER-SKU", "SKU"),
        ("observation_date", date(2026, 9, 15), "观察截点"),
        ("inventory_scope", "other_scope", "库存范围"),
        ("unit", "箱", "单位"),
        ("window_days", None, "窗口"),
        ("window_days", 7, "窗口"),
    ],
)
def test_acc230_alignment_fields_mismatch_marks_incomparable(
    field, value, reason_fragment
):
    reference = aligned_reference(**{field: value})
    result = calculate_replenishment(make_request(erp_reference=reference))

    comparison = result.erp_comparison
    assert comparison is not None
    assert comparison.status is ErpComparisonStatus.NOT_COMPARABLE
    assert comparison.label == "不可比"
    assert comparison.agent_qty == 240
    assert comparison.erp_qty == 240
    assert comparison.review_required is True
    assert reason_fragment in comparison.message
    assert "待计划员复核" in comparison.message


@pytest.mark.parametrize("bad_erp_qty", [None, -1, True, 240.0, "240", 240.5])
def test_invalid_erp_quantity_marks_incomparable(bad_erp_qty):
    reference = aligned_reference(quantity_sug_purchase=bad_erp_qty)
    result = calculate_replenishment(make_request(erp_reference=reference))

    comparison = result.erp_comparison
    assert comparison is not None
    assert comparison.status is ErpComparisonStatus.NOT_COMPARABLE
    assert comparison.label == "不可比"
    assert comparison.agent_qty == 240
    assert comparison.review_required is True
    assert "ERP" in comparison.message and "待计划员复核" in comparison.message


@pytest.mark.parametrize(
    "status",
    [
        ErpComparisonStatus.DIRECTION_DIFF,
        ErpComparisonStatus.QUANTITY_DIFF,
        ErpComparisonStatus.NOT_COMPARABLE,
    ],
)
def test_acc230_three_difference_cases_require_review_and_never_auto_transfer(status):
    cases = {
        ErpComparisonStatus.DIRECTION_DIFF: aligned_reference(quantity_sug_purchase=0),
        ErpComparisonStatus.QUANTITY_DIFF: aligned_reference(quantity_sug_purchase=241),
        ErpComparisonStatus.NOT_COMPARABLE: aligned_reference(window_days=14),
    }
    result = calculate_replenishment(make_request(erp_reference=cases[status]))

    assert result.erp_comparison is not None
    assert result.erp_comparison.status is status
    assert result.erp_comparison.review_required is True
    assert result.review_required is True
    assert result.draft_created is False
    assert result.purchase_execution_granted is False
    assert result.erp_writes == 0


# ---------------------------------------------------------------------------
# 受保护读取被 ERP 拒绝（403）：停止且不换高权账号重试
# ---------------------------------------------------------------------------


def test_acc230_erp_interface_forbidden_stops_protected_read_without_retry():
    registry = ErpRegistry({
        PLANNER.identity_id: ErpAuthorization(
            stores={SCOPE},
            allowed_interfaces=frozenset(),
        )
    })
    request = make_request(
        erp_reference=aligned_reference(),
        erp_registry=registry,
    )

    with pytest.raises(PermissionDenied) as excinfo:
        calculate_replenishment(request)
    message = str(excinfo.value)
    assert "拒绝接口" in message
    assert "不以高权账号重试" in message


def test_acc230_missing_erp_mapping_stops_protected_read():
    registry = ErpRegistry({})
    request = make_request(
        erp_reference=aligned_reference(),
        erp_registry=registry,
    )

    with pytest.raises(MissingErpMapping):
        calculate_replenishment(request)


def test_erp_reference_without_registry_stops_missing_mapping():
    """存在 ERP 对照数据但未提供授权映射时，按 FR-036/Q-038 缺映射停止。"""
    request = make_request(
        erp_reference=aligned_reference(quantity_sug_purchase=241),
        erp_registry=None,
    )

    with pytest.raises(MissingErpMapping) as excinfo:
        calculate_replenishment(request)
    assert "缺少映射" in str(excinfo.value)


def test_acc230_erp_scope_outside_intersection_stops_protected_read():
    registry = ErpRegistry({
        PLANNER.identity_id: ErpAuthorization(
            stores={"store-B"},
            allowed_interfaces={request_interface()},
        )
    })
    request = make_request(
        erp_reference=aligned_reference(),
        erp_registry=registry,
    )

    with pytest.raises(PermissionDenied):
        calculate_replenishment(request)


def request_interface() -> str:
    from supply.replenish import ERP_SUMMARY_INTERFACE

    return ERP_SUMMARY_INTERFACE
