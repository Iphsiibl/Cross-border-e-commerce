"""T-303 边界：缺失资料、零缺口、预算界点、幂等意图与供应商合规。

依据：specs/assets/FR-020.yaml rules（窗口、库存或规则资料不足停止；
零缺口不属于停止原因；检测时点）、Q-024、Q-025、Q-050、Q-051。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from stop_support import (
    IDEMPOTENCY_KEY,
    OBSERVATION,
    SCOPE,
    SKU,
    create_existing_draft,
    new_draft_store,
    valid_stop_input,
)
from supply.dedup import Draft
from supply.stops import (
    StopReason,
    StopStatus,
    SupplierCandidate,
    detect_stops,
    find_stop_issues,
    post_calculation_issues,
    pre_calculation_issues,
    pre_rounding_issues,
    supplier_compliance_issues,
)


# ---------------------------------------------------------------------------
# 零缺口与正常路径
# ---------------------------------------------------------------------------


def test_zero_gap_is_not_a_stop_reason():
    payload = valid_stop_input(
        sales_windows=({"window_days": 30, "net_sales_qty": 0},),
        on_hand=260,
        fba=40,
        suggested_qty=0,
        cargo_value_cny=Decimal("0"),
        budget_cny=Decimal("10000"),
    )

    result = detect_stops(payload)

    assert result.status is StopStatus.OK
    assert result.stopped is False
    assert result.stop_reason is None
    assert result.other_reasons == ()
    assert result.issues == ()
    assert result.message is None
    assert result.suggested_qty == 0


def test_valid_input_proceeds_without_stop():
    result = detect_stops(valid_stop_input())

    assert result.status is StopStatus.OK
    assert result.stop_reason is None
    assert result.message is None
    assert result.suggested_qty == 240


# ---------------------------------------------------------------------------
# 销量窗口缺失 / 资料不足
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("missing_sales", [None, (), [], "", "   ", {}])
def test_missing_or_empty_sales_window_stops_missing_sales(missing_sales):
    result = detect_stops(
        valid_stop_input(sales_windows=missing_sales, suggested_qty=None)
    )

    assert result.stop_reason == "missing_sales"
    assert "销量窗口" in result.message
    assert result.other_reasons == ()


def test_zero_sales_window_data_is_present_not_missing():
    payload = valid_stop_input(
        sales_windows=({"window_days": 30, "net_sales_qty": 0},),
        suggested_qty=0,
        cargo_value_cny=Decimal("0"),
    )
    assert detect_stops(payload).stopped is False


# ---------------------------------------------------------------------------
# 库存缺失 / 为负 / 非整数 / 可选 FBA
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_on_hand", [None, -1, -100, True, False, 1.5, "30"])
def test_missing_or_invalid_on_hand_stops_negative_inventory(bad_on_hand):
    result = detect_stops(
        valid_stop_input(on_hand=bad_on_hand, suggested_qty=None)
    )

    assert result.stop_reason == "negative_inventory"
    assert "库存" in result.message
    assert "on_hand" in result.message


def test_zero_on_hand_is_valid_inventory():
    result = detect_stops(valid_stop_input(on_hand=0, fba=0))
    assert result.status is StopStatus.OK


@pytest.mark.parametrize("bad_fba", [-1, -20, True, 2.5, "20"])
def test_negative_or_invalid_fba_stops_negative_inventory(bad_fba):
    result = detect_stops(
        valid_stop_input(fba=bad_fba, suggested_qty=None)
    )

    assert result.stop_reason == "negative_inventory"
    assert "FBA" in result.message


def test_missing_fba_stops_negative_inventory():
    """Q-025 资料不足即停：FBA 缺失不得当作正常，归 negative_inventory。"""
    result = detect_stops(
        valid_stop_input(fba=None, suggested_qty=None)
    )

    assert result.stopped is True
    assert result.stop_reason == "negative_inventory"
    assert result.other_reasons == ()
    assert "FBA" in result.message
    assert "缺失" in result.message


# ---------------------------------------------------------------------------
# 箱规边界
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_carton", [0, None, -1, -12, True, 1.5, "12"])
def test_invalid_carton_stops_invalid_carton(bad_carton):
    result = detect_stops(
        valid_stop_input(carton=bad_carton, suggested_qty=None)
    )

    assert result.stop_reason == "invalid_carton"
    assert "箱规" in result.message


def test_carton_one_is_valid():
    assert detect_stops(valid_stop_input(carton=1)).status is StopStatus.OK


# ---------------------------------------------------------------------------
# 货值与预算界点及资料不足
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cargo", "budget", "stopped"),
    [
        (Decimal("4800"), Decimal("4800"), False),
        (Decimal("4800"), Decimal("4799"), True),
        (Decimal("0"), Decimal("0"), False),
        (Decimal("500000"), Decimal("500000"), False),
        (Decimal("500000.01"), Decimal("500000"), True),
    ],
)
def test_budget_boundary_uses_exact_cny_values(cargo, budget, stopped):
    result = detect_stops(
        valid_stop_input(
            cargo_value_cny=cargo,
            budget_cny=budget,
            suggested_qty=0 if cargo == 0 else 240,
        )
    )

    if stopped:
        assert result.stop_reason == "budget_conflict"
        assert result.suggested_qty == (0 if cargo == 0 else 240)
    else:
        assert result.status is StopStatus.OK


def test_budget_accepts_integer_and_decimal_text():
    assert detect_stops(
        valid_stop_input(cargo_value_cny=600000, budget_cny="600000")
    ).status is StopStatus.OK
    result = detect_stops(
        valid_stop_input(cargo_value_cny="600000.01", budget_cny="600000")
    )
    assert result.stop_reason == "budget_conflict"


@pytest.mark.parametrize("missing", [None])
def test_missing_cargo_or_budget_stops_budget_conflict(missing):
    cargo_missing = detect_stops(
        valid_stop_input(cargo_value_cny=missing, suggested_qty=None)
    )
    assert cargo_missing.stop_reason == "budget_conflict"
    assert "货值" in cargo_missing.message

    budget_missing = detect_stops(
        valid_stop_input(budget_cny=missing, suggested_qty=None)
    )
    assert budget_missing.stop_reason == "budget_conflict"
    assert "预算" in budget_missing.message

    both_missing = detect_stops(
        valid_stop_input(cargo_value_cny=None, budget_cny=None, suggested_qty=None)
    )
    assert both_missing.stop_reason == "budget_conflict"
    assert "货值" in both_missing.message and "预算" in both_missing.message


@pytest.mark.parametrize("bad_money", [600000.0, True, "abc", float("nan"), Decimal("NaN"), Decimal("Infinity")])
def test_non_decimal_or_non_finite_money_stops_budget_conflict(bad_money):
    result = detect_stops(
        valid_stop_input(cargo_value_cny=bad_money, suggested_qty=None)
    )

    assert result.stop_reason == "budget_conflict"
    assert "货值" in result.message
    assert "Traceback" not in result.message


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("cargo_value_cny", Decimal("-1")),
        ("cargo_value_cny", -1),
        ("budget_cny", Decimal("-1")),
    ],
)
def test_negative_money_stops_budget_conflict(field, value):
    result = detect_stops(
        valid_stop_input(**{field: value}, suggested_qty=None)
    )

    assert result.stop_reason == "budget_conflict"
    assert ("货值" if field == "cargo_value_cny" else "预算") in result.message


# ---------------------------------------------------------------------------
# 幂等冲突边界（Q-050、Q-051）
# ---------------------------------------------------------------------------


def test_same_key_same_quantity_same_intent_is_not_stopped():
    store = new_draft_store()
    existing = create_existing_draft(store, quantity=240)

    result = detect_stops(
        valid_stop_input(
            suggested_qty=240,
            existing_draft=existing,
        )
    )

    assert result.status is StopStatus.OK
    assert result.stop_reason is None


def test_same_key_different_key_argument_does_not_conflict():
    """不同幂等键属于 duplicate_intent（Q-050），不是本模块停止原因。"""
    existing = Draft(
        draft_id="D1",
        idempotency_key=IDEMPOTENCY_KEY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
        quantity=240,
    )

    result = detect_stops(
        valid_stop_input(
            suggested_qty=230,
            existing_draft=existing,
            idempotency_key="K2",
        )
    )

    assert result.status is StopStatus.OK
    assert result.stop_reason is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"sku": "SKU-002"},
        {"observation_date": date(2026, 9, 17)},
        {"scope": "EU-FC"},
    ],
)
def test_same_key_same_quantity_different_intent_stops_conflict(overrides):
    """Q-051：同键同量但 SKU、观察日或范围不一致同样停止 idempotency_conflict。"""
    existing = Draft(
        draft_id="D1",
        idempotency_key=IDEMPOTENCY_KEY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
        quantity=240,
    )

    result = detect_stops(
        valid_stop_input(
            suggested_qty=240,
            existing_draft=existing,
            **overrides,
        )
    )

    assert result.stop_reason == "idempotency_conflict"
    assert "幂等键" in result.message
    assert "SKU" in result.message or "观察日" in result.message or "补货范围" in result.message


@pytest.mark.parametrize(
    "overrides",
    [
        {"sku": None},
        {"sku": ""},
        {"sku": "   "},
        {"observation_date": None},
        {"scope": None},
        {"scope": ""},
        {"scope": ()},
    ],
)
def test_same_key_same_quantity_missing_current_intent_field_stops_conflict(overrides):
    """Q-025、Q-051：同键同量时当前请求意图字段缺失不得静默放行，停止 idempotency_conflict。"""
    existing = Draft(
        draft_id="D1",
        idempotency_key=IDEMPOTENCY_KEY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
        quantity=240,
    )

    result = detect_stops(
        valid_stop_input(
            suggested_qty=240,
            existing_draft=existing,
            **overrides,
        )
    )

    assert result.stopped is True
    assert result.stop_reason == "idempotency_conflict"
    assert result.other_reasons == ()
    assert "幂等键" in result.message
    assert "缺失" in result.message
    assert "无法确认采购意图" in result.message


@pytest.mark.parametrize(
    "draft_overrides",
    [
        {"sku": None},
        {"sku": ""},
        {"observation_date": None},
        {"scope": ""},
        {"scope": ("US-FC", "")},
    ],
)
def test_same_key_same_quantity_missing_existing_draft_intent_field_stops_conflict(
    draft_overrides,
):
    """已有草稿的意图字段缺失同样无法确认一致，停止 idempotency_conflict。"""
    base = {
        "draft_id": "D1",
        "idempotency_key": IDEMPOTENCY_KEY,
        "sku": SKU,
        "observation_date": OBSERVATION,
        "scope": SCOPE,
        "quantity": 240,
    }
    base.update(draft_overrides)
    existing = Draft(**base)

    result = detect_stops(
        valid_stop_input(
            suggested_qty=240,
            existing_draft=existing,
        )
    )

    assert result.stopped is True
    assert result.stop_reason == "idempotency_conflict"
    assert result.other_reasons == ()
    assert "幂等键" in result.message
    assert "缺失" in result.message
    assert "无法确认采购意图" in result.message


@pytest.mark.parametrize("scope", [("A",), {"store": ""}, ("A", "B", "C"), ["A", "B"], ("A", 1)])
def test_q071_same_malformed_scope_is_not_a_valid_intent(scope):
    draft = Draft("D1", IDEMPOTENCY_KEY, SKU, OBSERVATION, scope, 240)
    result = detect_stops(valid_stop_input(scope=scope, existing_draft=draft))
    assert result.stop_reason == "idempotency_conflict"
    assert "补货范围" in result.message and "无效" in result.message


def test_q071_invalid_candidate_cannot_pass_by_claiming_ok():
    result = detect_stops(valid_stop_input(candidate_suppliers=(SupplierCandidate("", "ok"),)))
    assert result.stop_reason == "no_compliant_supplier"
    assert "无效" in result.message


@pytest.mark.parametrize("existing,current", [
    (-1, -1), (True, 1), (1, True), (0, 0), ("INVALID_TEXT", 240), (240, -1),
])
def test_same_key_rejects_invalid_draft_or_request_quantity(existing, current):
    draft = Draft("D1", IDEMPOTENCY_KEY, SKU, OBSERVATION, SCOPE, existing)
    result = detect_stops(valid_stop_input(existing_draft=draft, suggested_qty=current))
    assert result.stop_reason == "idempotency_conflict"
    assert "无效" in result.message and "INVALID_TEXT" not in result.message


@pytest.mark.parametrize("sku,observed,field", [
    (123, OBSERVATION, "SKU"),
    (SKU, "2026-09-16", "观察日"),
])
def test_same_malformed_intent_on_both_sides_cannot_match(sku, observed, field):
    draft = Draft("D1", IDEMPOTENCY_KEY, sku, observed, SCOPE, 240)
    result = detect_stops(valid_stop_input(existing_draft=draft, sku=sku, observation_date=observed))
    assert result.stop_reason == "idempotency_conflict"
    assert field in result.message and "无效" in result.message


def test_missing_sku_does_not_hide_an_independent_scope_conflict():
    draft = Draft("D1", IDEMPOTENCY_KEY, SKU, OBSERVATION, SCOPE, 240)
    result = detect_stops(valid_stop_input(existing_draft=draft, sku=None, scope="EU-FC"))
    assert result.stop_reason == "idempotency_conflict"
    assert "SKU缺失" in result.message and "补货范围不一致" in result.message
    assert "EU-FC" not in result.message


def test_secondary_stops_distinguish_missing_data_from_real_conflicts():
    result = detect_stops(valid_stop_input(sales_windows=None, fba=None, budget_cny=None))
    assert result.other_reasons == ("negative_inventory", "budget_conflict")
    assert "FBA" in result.message and "预算缺失" in result.message
    assert "库存为负" not in result.message and "货值超预算" not in result.message


def test_existing_draft_with_missing_current_quantity_stops_conflict():
    existing = Draft(
        draft_id="D1",
        idempotency_key=IDEMPOTENCY_KEY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
        quantity=240,
    )

    result = detect_stops(
        valid_stop_input(suggested_qty=None, existing_draft=existing)
    )

    assert result.stop_reason == "idempotency_conflict"
    assert "240" in result.message


def test_different_quantities_all_stop_conflict():
    existing = Draft(
        draft_id="D1",
        idempotency_key=IDEMPOTENCY_KEY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
        quantity=240,
    )
    for quantity in (1, 230, 241, 999):
        result = detect_stops(
            valid_stop_input(
                suggested_qty=quantity,
                existing_draft=existing,
                cargo_value_cny=Decimal("4800"),
            )
        )
        assert result.stop_reason == "idempotency_conflict"
        assert "240" in result.message
        assert str(quantity) in result.message


# ---------------------------------------------------------------------------
# 供应商合规边界
# ---------------------------------------------------------------------------


def test_one_compliant_supplier_among_candidates_does_not_stop():
    result = detect_stops(
        valid_stop_input(
            candidate_suppliers=(
                SupplierCandidate("SUP-A", "pending"),
                SupplierCandidate("SUP-B", "ok"),
            )
        )
    )
    assert result.status is StopStatus.OK


@pytest.mark.parametrize(
    "candidates",
    [
        None,
        (),
        [],
        "SUP-A",
        (SupplierCandidate("SUP-A", "OK"),),
        (SupplierCandidate("SUP-A", "ok "),),
        (SimpleNamespace(supplier_id="SUP-A", compliance="pending"),),
        (SimpleNamespace(supplier_id="SUP-A"),),
        (object(),),
    ],
)
def test_no_compliant_suppliers_stops_no_compliant_supplier(candidates):
    result = detect_stops(
        valid_stop_input(candidate_suppliers=candidates, suggested_qty=240)
    )

    assert result.stop_reason == "no_compliant_supplier"
    assert "供应商" in result.message
    assert "no_compliant_supplier" in result.message


# ---------------------------------------------------------------------------
# 检测时点划分与资料不足的默认输入
# ---------------------------------------------------------------------------


def test_stage_checks_follow_fr020_detection_points():
    payload = valid_stop_input(
        sales_windows=None,
        on_hand=-1,
        carton=0,
        cargo_value_cny=Decimal("600000"),
        budget_cny=Decimal("500000"),
        suggested_qty=230,
        existing_draft=Draft(
            draft_id="D1",
            idempotency_key=IDEMPOTENCY_KEY,
            sku=SKU,
            observation_date=OBSERVATION,
            scope=SCOPE,
            quantity=240,
        ),
        candidate_suppliers=(),
    )

    assert [issue.reason for issue in pre_calculation_issues(payload)] == [
        StopReason.MISSING_SALES,
        StopReason.NEGATIVE_INVENTORY,
    ]
    assert [issue.reason for issue in pre_rounding_issues(payload)] == [
        StopReason.INVALID_CARTON,
    ]
    assert [issue.reason for issue in post_calculation_issues(payload)] == [
        StopReason.BUDGET_CONFLICT,
        StopReason.IDEMPOTENCY_CONFLICT,
    ]
    assert [issue.reason for issue in supplier_compliance_issues(payload)] == [
        StopReason.NO_COMPLIANT_SUPPLIER,
    ]
    assert [issue.reason for issue in find_stop_issues(payload)] == [
        StopReason.MISSING_SALES,
        StopReason.NEGATIVE_INVENTORY,
        StopReason.INVALID_CARTON,
        StopReason.BUDGET_CONFLICT,
        StopReason.IDEMPOTENCY_CONFLICT,
        StopReason.NO_COMPLIANT_SUPPLIER,
    ]


def test_empty_input_stops_on_missing_data_and_names_missing_items():
    from supply.stops import StopCheckInput

    result = detect_stops(StopCheckInput())

    assert result.stopped is True
    assert result.stop_reason == "missing_sales"
    assert result.other_reasons == (
        "negative_inventory",
        "invalid_carton",
        "budget_conflict",
        "no_compliant_supplier",
    )
    assert "销量窗口" in result.message
    assert "库存" in result.message
    assert "箱规" in result.message
    assert "货值" in result.message
    assert "供应商" in result.message
