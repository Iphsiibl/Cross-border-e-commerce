"""ACC-218、ACC-219：固定半自动档的策略判定与审批链（FR-031）。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from supply.policy import (
    POLICY_VERSION,
    ActionIntent,
    ActionType,
    ApprovalNode,
    PolicyOutcome,
    RiskLevel,
    decide_action_policy,
)
from supply.route import ROUTE_POLICY_VERSION

from policy_support import planner_initiator, standard_pool

PURCHASE_MANAGER = ApprovalNode.PURCHASE_MANAGER
FINANCE_REVIEW = ApprovalNode.FINANCE_REVIEW
OWNER = ApprovalNode.OWNER


# ---------------------------------------------------------------------------
# ACC-218 付款始终 deny，只读始终 auto 且无审批人
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "amount",
    ["0.01", "100", "9999.99", "10000", "500000", "500000.01", "999999999"],
)
def test_acc218_payment_is_always_denied_regardless_of_amount(amount: str):
    decision = decide_action_policy(ActionIntent(ActionType.PAYMENT, Decimal(amount)))
    assert decision.outcome is PolicyOutcome.DENY
    assert decision.approvers == ()
    assert isinstance(decision.reason, str) and decision.reason.strip()
    assert decision.stop_reason is None


def test_payment_with_missing_amount_is_still_denied():
    """付款是安全底线：金额缺失也不改变拒绝结论，只保留缺金额原因。"""
    decision = decide_action_policy(ActionIntent(ActionType.PAYMENT, None))
    assert decision.outcome is PolicyOutcome.DENY
    assert decision.risk_level is None
    assert decision.approvers == ()
    assert isinstance(decision.reason, str) and decision.reason.strip()


@pytest.mark.parametrize(
    "amount",
    ["0", "100", "9999.99", "10000", "500000", "500000.01", "999999999"],
)
def test_acc218_read_is_always_auto_without_approvers(amount: str):
    decision = decide_action_policy(ActionIntent(ActionType.READ, Decimal(amount)))
    assert decision.outcome is PolicyOutcome.AUTO
    assert decision.approvers == ()
    assert decision.reason is None
    assert decision.stop_reason is None


def test_read_without_amount_is_still_auto():
    decision = decide_action_policy(ActionIntent(ActionType.READ, None))
    assert decision.outcome is PolicyOutcome.AUTO
    assert decision.risk_level is None
    assert decision.approvers == ()


def test_read_requires_no_initiator_or_approver_pool():
    decision = decide_action_policy(
        ActionIntent(ActionType.READ, Decimal("500000.01")),
        initiator=None,
        approvers=(),
    )
    assert decision.outcome is PolicyOutcome.AUTO
    assert decision.approvers == ()


# ---------------------------------------------------------------------------
# ACC-219 写操作：低/中风险单审「采购经理」，高风险多审「采购经理、财务、负责人」
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("amount", ["0", "4800", "9999.99"])
def test_acc219_low_write_requires_single_purchase_manager_approval(amount: str):
    initiator = planner_initiator()
    decision = decide_action_policy(
        ActionIntent(ActionType.WRITE, Decimal(amount)),
        initiator=initiator,
        approvers=standard_pool(),
    )
    assert decision.outcome is PolicyOutcome.APPROVAL
    assert decision.outcome == "approval"
    assert decision.risk_level is RiskLevel.LOW
    assert decision.approver_labels == ("采购经理",)
    assert [a.node for a in decision.approvers] == [PURCHASE_MANAGER]
    assert decision.approver_ids == ("pm-alice",)
    assert decision.reason is None
    assert decision.stop_reason is None


@pytest.mark.parametrize("amount", ["10000", "500000"])
def test_acc219_medium_write_requires_single_purchase_manager_approval(amount: str):
    decision = decide_action_policy(
        ActionIntent(ActionType.WRITE, Decimal(amount)),
        initiator=planner_initiator(),
        approvers=standard_pool(),
    )
    assert decision.outcome is PolicyOutcome.APPROVAL
    assert decision.risk_level is RiskLevel.MEDIUM
    assert decision.approver_labels == ("采购经理",)
    assert decision.approver_ids == ("pm-alice",)


@pytest.mark.parametrize("amount", ["500000.01", "1000000"])
def test_acc219_high_write_requires_serial_multi_approval_chain(amount: str):
    decision = decide_action_policy(
        ActionIntent(ActionType.WRITE, Decimal(amount)),
        initiator=planner_initiator(),
        approvers=standard_pool(),
    )
    assert decision.outcome is PolicyOutcome.MULTI_APPROVAL
    assert decision.outcome == "multi_approval"
    assert decision.risk_level is RiskLevel.HIGH
    assert decision.approver_labels == ("采购经理", "财务", "负责人")
    assert [a.node for a in decision.approvers] == [
        PURCHASE_MANAGER,
        FINANCE_REVIEW,
        OWNER,
    ]
    assert decision.approver_ids == ("pm-alice", "fin-carol", "owner-dave")
    assert len(set(decision.approver_ids)) == 3


def test_write_uses_original_amount_not_display_rounding():
    """9999.995 与 500000.004 均按原值分档，展示舍入不改变审批链。"""
    low_side = decide_action_policy(
        ActionIntent(ActionType.WRITE, Decimal("9999.995")),
        initiator=planner_initiator(),
        approvers=standard_pool(),
    )
    assert low_side.risk_level is RiskLevel.LOW
    assert low_side.outcome is PolicyOutcome.APPROVAL

    high_side = decide_action_policy(
        ActionIntent(ActionType.WRITE, Decimal("500000.004")),
        initiator=planner_initiator(),
        approvers=standard_pool(),
    )
    assert high_side.risk_level is RiskLevel.HIGH
    assert high_side.outcome is PolicyOutcome.MULTI_APPROVAL


@pytest.mark.parametrize("amount", [None, "", "abc", Decimal("-1"), Decimal("NaN")])
def test_write_with_missing_or_invalid_amount_stops_without_outcome(amount):
    """金额缺失时停止，不按 0 分档，也不给出策略判定或审批链。"""
    decision = decide_action_policy(
        ActionIntent(ActionType.WRITE, amount),
        initiator=planner_initiator(),
        approvers=standard_pool(),
    )
    assert decision.outcome is None
    assert decision.risk_level is None
    assert decision.approvers == ()
    assert isinstance(decision.stop_reason, str) and decision.stop_reason.strip()
    assert decision.stopped is True


def test_action_intent_carries_reversibility_and_idempotency_key():
    intent = ActionIntent(
        ActionType.WRITE,
        Decimal("4800"),
        reversibility=False,
        idempotency_key="K1",
    )
    assert intent.reversibility is False
    assert intent.idempotency_key == "K1"

    decision = decide_action_policy(
        intent,
        initiator=planner_initiator(),
        approvers=standard_pool(),
    )
    assert decision.outcome is PolicyOutcome.APPROVAL


def test_policy_version_is_stamped_and_aligned_with_t304():
    """FR-030 的固定阈值版本与 T-304 同源（§9.2.4、Q-023），暂沿用同一版本标识。"""
    assert POLICY_VERSION == ROUTE_POLICY_VERSION == "supply_route_v1.0"
    decision = decide_action_policy(ActionIntent(ActionType.READ, Decimal("100")))
    assert decision.policy_version == POLICY_VERSION


def test_approval_node_wire_values_and_labels():
    assert PURCHASE_MANAGER.value == "purchase_manager"
    assert FINANCE_REVIEW.value == "finance_review"
    assert OWNER.value == "owner"
    assert PURCHASE_MANAGER.label == "采购经理"
    assert FINANCE_REVIEW.label == "财务"
    assert OWNER.label == "负责人"
    assert PolicyOutcome.AUTO == "auto"
    assert PolicyOutcome.DENY == "deny"


def test_release_registers_thresholds_and_the_effective_write_matrix_together():
    from supply.policy import ApprovalNode, POLICY_RELEASE, RiskLevel

    assert POLICY_RELEASE.version == "supply_route_v1.0"
    assert POLICY_RELEASE.thresholds_cny == (Decimal("10000"), Decimal("500000"))
    assert POLICY_RELEASE.write_approvals == {
        RiskLevel.LOW: (PolicyOutcome.APPROVAL, (ApprovalNode.PURCHASE_MANAGER,)),
        RiskLevel.MEDIUM: (PolicyOutcome.APPROVAL, (ApprovalNode.PURCHASE_MANAGER,)),
        RiskLevel.HIGH: (
            PolicyOutcome.MULTI_APPROVAL,
            (ApprovalNode.PURCHASE_MANAGER, ApprovalNode.FINANCE_REVIEW, ApprovalNode.OWNER),
        ),
    }


@pytest.mark.parametrize(
    ("action", "outcome"),
    [
        (ActionType.PAYMENT, PolicyOutcome.DENY),
        (ActionType.READ, PolicyOutcome.AUTO),
        (ActionType.WRITE, None),
    ],
)
@pytest.mark.parametrize("amount", [True, 12.5, (0, (1, 2, 3), 0)])
def test_invalid_amount_type_never_prevents_a_safe_action_decision(action, outcome, amount):
    decision = decide_action_policy(ActionIntent(action, amount))
    assert decision.outcome is outcome
    assert decision.risk_level is None
    assert decision.approvers == ()
    assert decision.stopped is (action is ActionType.WRITE)
