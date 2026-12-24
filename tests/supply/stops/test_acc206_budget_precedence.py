"""T-303 ACC-206：超预算不减量；多类同时命中返回首个原因并附其余命中项。

依据：specs/assets/FR-020.yaml、specs/index.yaml T-303、
FR-020 异常与边界「同一输入同时满足多类原因时返回首个命中原因并附其余命中列表」、
ACC-206。
"""

from __future__ import annotations

from decimal import Decimal

from stop_support import (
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
from supply.stops import StopReason, StopStatus, detect_stops, find_stop_issues


def test_acc206_budget_conflict_keeps_calculated_suggested_quantity():
    payload = valid_stop_input(
        cargo_value_cny=Decimal("600000"),
        budget_cny=Decimal("500000"),
        suggested_qty=240,
    )

    result = detect_stops(payload)

    assert result.status is StopStatus.STOPPED
    assert result.stop_reason == "budget_conflict"
    assert result.stop_reason is StopReason.BUDGET_CONFLICT
    assert result.suggested_qty == 240
    assert result.suggested_qty == payload.suggested_qty
    # 预算 500000 / 货值 600000 折算到建议量约为 200，不得出现在输出中。
    assert "200" not in result.message
    assert "不自动减量" in result.message


def test_acc206_budget_conflict_does_not_scale_down_quantity_even_when_exact_ratio():
    """货值 9600 预算 4800 建议量 240：不得把建议量降为 120。"""
    result = detect_stops(
        valid_stop_input(
            cargo_value_cny=Decimal("9600"),
            budget_cny=Decimal("4800"),
            suggested_qty=240,
        )
    )

    assert result.stop_reason == "budget_conflict"
    assert result.suggested_qty == 240
    assert "120" not in result.message


def test_acc206_negative_inventory_and_invalid_carton_returns_first_with_other():
    payload = valid_stop_input(on_hand=-1, carton=0, suggested_qty=None)

    result = detect_stops(payload)

    assert result.stopped is True
    assert result.status is StopStatus.STOPPED
    assert result.stop_reason == "negative_inventory"
    assert result.other_reasons == ("invalid_carton",)
    assert [issue.reason for issue in result.issues] == [
        StopReason.NEGATIVE_INVENTORY,
        StopReason.INVALID_CARTON,
    ]
    assert "negative_inventory" in result.message
    assert "invalid_carton" in result.message
    assert "同时命中" in result.message


def test_acc206_all_six_issues_follow_fixed_detection_order():
    store = new_draft_store()
    existing = create_existing_draft(store, quantity=240)
    # 同时命中全部六类：以缺失销量为构造起点，逐项叠加其他异常。
    payload = valid_stop_input(
        sales_windows=None,
        on_hand=-1,
        carton=0,
        cargo_value_cny=Decimal("600000"),
        budget_cny=Decimal("500000"),
        suggested_qty=230,
        existing_draft=existing,
        candidate_suppliers=(),
    )

    issues = find_stop_issues(payload)
    result = detect_stops(payload)

    assert [issue.reason for issue in issues] == [
        StopReason.MISSING_SALES,
        StopReason.NEGATIVE_INVENTORY,
        StopReason.INVALID_CARTON,
        StopReason.BUDGET_CONFLICT,
        StopReason.IDEMPOTENCY_CONFLICT,
        StopReason.NO_COMPLIANT_SUPPLIER,
    ]
    assert result.stop_reason == "missing_sales"
    assert result.other_reasons == (
        "negative_inventory",
        "invalid_carton",
        "budget_conflict",
        "idempotency_conflict",
        "no_compliant_supplier",
    )
    for code in (
        "missing_sales",
        "negative_inventory",
        "invalid_carton",
        "budget_conflict",
        "idempotency_conflict",
        "no_compliant_supplier",
    ):
        assert code in result.message


def test_acc206_individual_payloads_have_no_extra_reasons():
    store = new_draft_store()
    existing = create_existing_draft(store, quantity=240)
    payloads = [
        (missing_sales_input(), "missing_sales"),
        (negative_inventory_input(), "negative_inventory"),
        (invalid_carton_input(), "invalid_carton"),
        (budget_conflict_input(), "budget_conflict"),
        (idempotency_conflict_input(existing), "idempotency_conflict"),
        (no_compliant_supplier_input(), "no_compliant_supplier"),
    ]
    for payload, expected in payloads:
        result = detect_stops(payload)
        assert result.stop_reason == expected
        assert result.other_reasons == ()
