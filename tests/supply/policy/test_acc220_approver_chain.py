"""ACC-220：未知动作类型拒绝；多审节点互异且发起人不得自审（FR-031、Q-014）。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from access.scope import PermissionDenied, Role
from supply.policy import (
    ActionIntent,
    ActionType,
    ApprovalNode,
    PolicyOutcome,
    decide_action_policy,
)

from policy_support import (
    FINANCE_REVIEW,
    OWNER,
    PURCHASE_MANAGER,
    make_identity,
    planner_initiator,
    standard_pool,
)

HIGH_WRITE = ActionIntent(ActionType.WRITE, Decimal("500000.01"))
LOW_WRITE = ActionIntent(ActionType.WRITE, Decimal("4800"))


# ---------------------------------------------------------------------------
# 未知动作类型 deny 并说明原因
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "action_type", ["foo", "TEST_SECRET_IDENTIFIER", {"unexpected": "TEST_SECRET_IDENTIFIER"}]
)
def test_acc220_unknown_action_type_is_denied_without_echoing_input(action_type):
    decision = decide_action_policy(
        ActionIntent(action_type, Decimal("100")),
        initiator=planner_initiator(),
        approvers=standard_pool(),
    )
    assert decision.outcome is PolicyOutcome.DENY
    assert decision.approvers == ()
    assert decision.risk_level is None
    assert isinstance(decision.reason, str)
    assert "未知动作类型" in decision.reason
    assert "TEST_SECRET_IDENTIFIER" not in decision.reason
    assert "foo" not in decision.reason


@pytest.mark.parametrize("action_type", ["", "READ", "Write", None, 123])
def test_other_non_enum_action_types_are_denied_with_reason(action_type):
    decision = decide_action_policy(
        ActionIntent(action_type, Decimal("100")),
        initiator=planner_initiator(),
        approvers=standard_pool(),
    )
    assert decision.outcome is PolicyOutcome.DENY
    assert decision.approvers == ()
    assert isinstance(decision.reason, str) and decision.reason.strip()


# ---------------------------------------------------------------------------
# 多审节点互异且发起人不得自审
# ---------------------------------------------------------------------------


def test_acc220_initiator_purchase_manager_gets_another_authorized_pm():
    """发起人本身是获授权的采购经理时，采购经理节点须由另一名获授权采购经理担任。"""
    pm_initiator = make_identity("pm-1", nodes=(PURCHASE_MANAGER,))
    other_pm = make_identity("pm-2", nodes=(PURCHASE_MANAGER,))
    finance = make_identity("fin-1", nodes=(FINANCE_REVIEW,))
    owner = make_identity("owner-1", nodes=(OWNER,))

    decision = decide_action_policy(
        HIGH_WRITE,
        initiator=pm_initiator,
        approvers=[pm_initiator, other_pm, finance, owner],
    )

    assert decision.outcome is PolicyOutcome.MULTI_APPROVAL
    mapping = {a.node: a.approver_id for a in decision.approvers}
    assert mapping == {
        ApprovalNode.PURCHASE_MANAGER: "pm-2",
        ApprovalNode.FINANCE_REVIEW: "fin-1",
        ApprovalNode.OWNER: "owner-1",
    }
    assert "pm-1" not in decision.approver_ids
    assert len(set(decision.approver_ids)) == 3
    assert decision.approver_labels == ("采购经理", "财务", "负责人")


def test_single_approval_also_uses_another_pm_when_initiator_is_pm():
    pm_initiator = make_identity("pm-1", nodes=(PURCHASE_MANAGER,))
    other_pm = make_identity("pm-2", nodes=(PURCHASE_MANAGER,))

    decision = decide_action_policy(
        LOW_WRITE,
        initiator=pm_initiator,
        approvers=[pm_initiator, other_pm],
    )

    assert decision.outcome is PolicyOutcome.APPROVAL
    assert decision.approver_labels == ("采购经理",)
    assert decision.approver_ids == ("pm-2",)


def test_initiator_only_authorized_pm_cannot_self_approve_and_is_denied():
    pm_initiator = make_identity("pm-1", nodes=(PURCHASE_MANAGER,))
    finance = make_identity("fin-1", nodes=(FINANCE_REVIEW,))
    owner = make_identity("owner-1", nodes=(OWNER,))

    decision = decide_action_policy(
        HIGH_WRITE,
        initiator=pm_initiator,
        approvers=[pm_initiator, finance, owner],
    )

    assert decision.outcome is PolicyOutcome.DENY
    assert decision.approvers == ()
    assert isinstance(decision.reason, str) and decision.reason.strip()


def test_initiator_finance_is_excluded_from_finance_node():
    finance_initiator = make_identity("fin-1", nodes=(FINANCE_REVIEW,))
    other_finance = make_identity("fin-2", nodes=(FINANCE_REVIEW,))
    pm = make_identity("pm-1", nodes=(PURCHASE_MANAGER,))
    owner = make_identity("owner-1", nodes=(OWNER,))

    decision = decide_action_policy(
        HIGH_WRITE,
        initiator=finance_initiator,
        approvers=[finance_initiator, other_finance, pm, owner],
    )

    assert decision.outcome is PolicyOutcome.MULTI_APPROVAL
    mapping = {a.node: a.approver_id for a in decision.approvers}
    assert mapping[ApprovalNode.FINANCE_REVIEW] == "fin-2"
    assert "fin-1" not in decision.approver_ids
    assert len(set(decision.approver_ids)) == 3


def test_multi_approval_nodes_remain_distinct_when_some_people_hold_multiple_grants():
    """贪心首配会失败但存在三人互异方案时，仍须给出互异分配。"""
    a = make_identity("a", nodes=(PURCHASE_MANAGER, OWNER))
    b = make_identity("b", nodes=(PURCHASE_MANAGER,))
    c = make_identity("c", nodes=(FINANCE_REVIEW, OWNER))

    decision = decide_action_policy(HIGH_WRITE, initiator=planner_initiator(), approvers=[a, b, c])

    assert decision.outcome is PolicyOutcome.MULTI_APPROVAL
    mapping = {a.node.value: a.approver_id for a in decision.approvers}
    assert mapping == {
        PURCHASE_MANAGER: "b",
        FINANCE_REVIEW: "c",
        OWNER: "a",
    }
    assert len(set(decision.approver_ids)) == 3


def test_multi_approval_denied_when_fewer_than_three_distinct_authorized_people():
    both = (PURCHASE_MANAGER, FINANCE_REVIEW, OWNER)
    a = make_identity("a", nodes=both)
    b = make_identity("b", nodes=both)

    decision = decide_action_policy(HIGH_WRITE, initiator=planner_initiator(), approvers=[a, b])

    assert decision.outcome is PolicyOutcome.DENY
    assert decision.approvers == ()
    assert isinstance(decision.reason, str) and decision.reason.strip()


# ---------------------------------------------------------------------------
# 失败、边界与输入校验
# ---------------------------------------------------------------------------


def test_write_requiring_approval_without_initiator_is_denied():
    decision = decide_action_policy(
        LOW_WRITE,
        initiator=None,
        approvers=standard_pool(),
    )
    assert decision.outcome is PolicyOutcome.DENY
    assert decision.approvers == ()
    assert isinstance(decision.reason, str) and decision.reason.strip()


def test_denied_when_required_node_has_no_authorized_approver():
    pool = [
        make_identity("pm-1", nodes=(PURCHASE_MANAGER,)),
        make_identity("fin-1", nodes=(FINANCE_REVIEW,)),
    ]
    decision = decide_action_policy(HIGH_WRITE, initiator=planner_initiator(), approvers=pool)
    assert decision.outcome is PolicyOutcome.DENY
    assert decision.approvers == ()
    assert isinstance(decision.reason, str) and decision.reason.strip()


def test_candidates_without_node_grant_are_not_selected():
    """业务角色不自动获得审批权（Q-014）：无节点授权的计划员不能成为审批人。"""
    pool = [
        make_identity("planner-no-grant", role=Role.PLANNER),
        make_identity("pm-1", nodes=(PURCHASE_MANAGER,)),
    ]
    decision = decide_action_policy(
        ActionIntent(ActionType.WRITE, Decimal("4800")),
        initiator=make_identity("other-planner"),
        approvers=pool,
    )
    assert decision.outcome is PolicyOutcome.APPROVAL
    assert decision.approver_ids == ("pm-1",)


def test_invalid_initiator_object_is_rejected():
    with pytest.raises(PermissionDenied):
        decide_action_policy(LOW_WRITE, initiator="id-planner", approvers=standard_pool())


def test_invalid_approver_object_is_rejected():
    with pytest.raises(PermissionDenied):
        decide_action_policy(
            LOW_WRITE,
            initiator=planner_initiator(),
            approvers=["not-a-controlled-identity"],
        )


def test_standard_pool_is_not_modified_by_decision():
    pool = standard_pool()
    snapshot = list(pool)
    decision = decide_action_policy(HIGH_WRITE, initiator=planner_initiator(), approvers=pool)
    assert decision.outcome is PolicyOutcome.MULTI_APPROVAL
    assert pool == snapshot
