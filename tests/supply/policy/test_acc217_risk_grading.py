"""ACC-217：按 CNY 原值分档（FR-030），缺金额停止，付款意图先分档再由 FR-031 拒绝。"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

import pytest

from supply.policy import (
    POLICY_VERSION,
    ActionIntent,
    ActionType,
    PolicyOutcome,
    RiskLevel,
    assess_risk,
    decide_action_policy,
)

LOW = RiskLevel.LOW
MEDIUM = RiskLevel.MEDIUM
HIGH = RiskLevel.HIGH


def test_acc217_four_reference_amounts_map_to_low_medium_medium_high():
    assert assess_risk(Decimal("9999.99"), ActionType.WRITE).risk_level is LOW
    assert assess_risk(Decimal("10000"), ActionType.WRITE).risk_level is MEDIUM
    assert assess_risk(Decimal("500000"), ActionType.WRITE).risk_level is MEDIUM
    assert assess_risk(Decimal("500000.01"), ActionType.WRITE).risk_level is HIGH


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (Decimal("0"), LOW),
        (Decimal("0.01"), LOW),
        (Decimal("9999.99"), LOW),
        (Decimal("10000.00"), MEDIUM),
        (Decimal("10000.01"), MEDIUM),
        (Decimal("499999.99"), MEDIUM),
        (Decimal("500000.00"), MEDIUM),
        (Decimal("500000.01"), HIGH),
        (Decimal("100000000"), HIGH),
    ],
)
def test_q023_thresholds_and_neighbouring_cents(amount: Decimal, expected: RiskLevel):
    assert assess_risk(amount, ActionType.WRITE).risk_level is expected


def test_display_rounding_does_not_change_risk_tier():
    """阈值比较使用未舍入原值（Q-023、Q-031），展示舍入不改变档位。"""
    low_side = Decimal("9999.995")
    assert low_side.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("10000.00")
    assert assess_risk(low_side, ActionType.WRITE).risk_level is LOW

    high_side = Decimal("500000.004")
    assert high_side.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("500000.00")
    assert assess_risk(high_side, ActionType.WRITE).risk_level is HIGH


def test_integer_and_decimal_text_amounts_are_accepted_exactly():
    assert assess_risk(9999, ActionType.WRITE).risk_level is LOW
    assert assess_risk(10000, ActionType.WRITE).risk_level is MEDIUM
    assert assess_risk("500000.01", ActionType.WRITE).risk_level is HIGH
    assert assess_risk("9999.995", ActionType.WRITE).risk_level is LOW


@pytest.mark.parametrize("amount", [None, "", "abc", "1O00", "1 000"])
def test_missing_or_unparsable_amount_stops_without_risk_level(amount):
    """缺金额或金额无法解析时返回停止原因，不按 0 分档（C-04）。"""
    assessment = assess_risk(amount, ActionType.WRITE)
    assert assessment.risk_level is None
    assert isinstance(assessment.stop_reason, str) and assessment.stop_reason.strip()
    assert assessment.stopped is True


@pytest.mark.parametrize(
    "amount",
    [
        Decimal("-0.01"),
        Decimal("-1"),
        Decimal("-500000"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_negative_or_non_finite_amount_stops_without_risk_level(amount: Decimal):
    assessment = assess_risk(amount, ActionType.WRITE)
    assert assessment.risk_level is None
    assert isinstance(assessment.stop_reason, str) and assessment.stop_reason.strip()
    assert assessment.stopped is True


def test_float_and_bool_amounts_are_rejected():
    """ADR-0002：禁止从浮点构造金额，bool 同样属于调用方错误。"""
    with pytest.raises(TypeError):
        assess_risk(9999.99, ActionType.WRITE)
    with pytest.raises(TypeError):
        assess_risk(True, ActionType.WRITE)


def test_acc217_payment_100_is_graded_low_then_denied_by_fr031():
    """付款意图先按金额得到 low，再由 FR-031 判定为 deny。"""
    assessment = assess_risk(Decimal("100"), ActionType.PAYMENT)
    assert assessment.risk_level is LOW
    assert assessment.stopped is False

    decision = decide_action_policy(ActionIntent(ActionType.PAYMENT, Decimal("100")))
    assert decision.risk_level is LOW
    assert decision.outcome is PolicyOutcome.DENY


def test_risk_assessment_records_action_type_and_policy_version():
    assessment = assess_risk(Decimal("100"), ActionType.PAYMENT)
    assert assessment.action_type is ActionType.PAYMENT
    assert assessment.policy_version == POLICY_VERSION
    assert assess_risk(Decimal("100"), "read").action_type == "read"
