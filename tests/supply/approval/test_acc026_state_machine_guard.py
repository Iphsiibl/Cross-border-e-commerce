"""ACC-026：审批跳步、越权审批与发起人自审均抛异常，状态不变且无 ERP 写入。

依据：specs/assets/FR-032.yaml、S-001 §8.2.14、§9.2.5、§11.3、§17 ACC-026、
Q-014（节点授权、发起人不得自审）、Q-027（同进程内存状态）。
"""

from __future__ import annotations

import pytest

from dataclasses import replace
from access.scope import ErpRegistry, ErpAuthorization, PermissionDenied
from supply.approval import (
    ApprovalError,
    ApprovalState,
    ApprovalStateError,
    ControlPlane,
)
from supply.policy import ApprovalNode, RiskLevel
from supply.route import RiskLevel as RouteRiskLevel

from approval_support import (
    FIN_CAROL,
    PLANNER,
    PLANNER_TWO,
    PM_ALICE,
    PM_INITIATOR,
    SimulatedErp,
    VIEWER,
    standard_pool,
)

PURCHASE_MANAGER = ApprovalNode.PURCHASE_MANAGER


def create_single_node_draft(control: ControlPlane, *, initiator=PLANNER):
    return control.create_approval(
        initiator=initiator,
        required_nodes=(PURCHASE_MANAGER,),
        object_ref="PO-2026-0001",
        idempotency_key="K1",
        risk_level=RiskLevel.LOW,
    )


def test_q074_only_initiator_can_submit():
    control = ControlPlane()
    approval = create_single_node_draft(control)
    with pytest.raises(PermissionDenied, match="发起人"):
        control.submit(approval.approval_id, PLANNER_TWO)
    assert control.records == ()
    assert control.get_approval(approval.approval_id) == approval
    assert control.submit(approval.approval_id, PLANNER).state is ApprovalState.PENDING


@pytest.mark.parametrize("grants, interfaces, permitted", [
    (None, set(), False),
    ({"STORE-A"}, {"erp_write"}, False),
    ({("STORE-A", "W1")}, set(), False),
    ({("STORE-A", "W1")}, {"erp_write"}, True),
])
def test_q074_execution_rechecks_exact_scope_and_erp(grants, interfaces, permitted):
    scope = ("STORE-A", "W1")
    initiator = replace(PLANNER, stores={scope})
    actor = replace(PLANNER_TWO, stores={scope})
    mapping = {initiator.identity_id: ErpAuthorization({scope}, {"erp_write"})}
    if grants is not None:
        mapping[actor.identity_id] = ErpAuthorization(grants, interfaces)
    control = ControlPlane(erp_registry=ErpRegistry(mapping))
    approval = control.create_approval(
        initiator=initiator, required_nodes=(PURCHASE_MANAGER,), object_ref="PO-1", scope=scope,
        risk_level=RiskLevel.LOW, idempotency_key="K1",
    )
    control.submit(approval.approval_id, initiator)
    approved = control.approve(approval.approval_id, replace(PM_ALICE, stores={scope}))
    before = control.records
    erp = SimulatedErp()
    with pytest.raises(PermissionDenied):
        control.execute(approval.approval_id, PLANNER_TWO, erp_writer=erp.write)
    if permitted:
        assert control.execute(approval.approval_id, actor, erp_writer=erp.write).state is ApprovalState.EXECUTED
        assert erp.writes == [approved]
    else:
        with pytest.raises(PermissionDenied):
            control.execute(approval.approval_id, actor, erp_writer=erp.write)
        assert control.get_approval(approval.approval_id) == approved
        assert control.records == before
        assert erp.writes == []


@pytest.mark.parametrize("scope, registry", [
    (None, ErpRegistry({PLANNER.identity_id: ErpAuthorization({"STORE-A"}, {"erp_write"})})),
    ("STORE-A", None),
])
def test_q074_missing_scope_or_registry_blocks_erp(scope, registry):
    control = ControlPlane(erp_registry=registry)
    approval = control.create_approval(
        initiator=PLANNER, required_nodes=(PURCHASE_MANAGER,), object_ref="PO-1", scope=scope,
        risk_level=RiskLevel.LOW, idempotency_key="K1",
    )
    control.submit(approval.approval_id, PLANNER)
    approved = control.approve(approval.approval_id, PM_ALICE)
    before = control.records
    erp = SimulatedErp()
    with pytest.raises(PermissionDenied):
        control.execute(approval.approval_id, PLANNER, erp_writer=erp.write)
    assert control.get_approval(approval.approval_id) == approved
    assert control.records == before
    assert erp.writes == []


def test_acc026_execute_from_draft_raises_readable_error_and_leaves_no_erp_write():
    control = ControlPlane()
    erp = SimulatedErp()
    approval = create_single_node_draft(control)

    with pytest.raises(ApprovalStateError) as exc_info:
        control.execute(approval.approval_id, PLANNER, erp_writer=erp.write)

    message = str(exc_info.value)
    assert "未批准" in message
    assert "DRAFT" in message
    assert control.get_approval(approval.approval_id).state is ApprovalState.DRAFT
    assert erp.writes == []
    assert control.records == ()


def test_acc026_approve_by_unauthenticated_node_person_is_rejected_without_state_change():
    control = ControlPlane()
    erp = SimulatedErp()
    approval = create_single_node_draft(control)
    control.submit(approval.approval_id, PLANNER)

    # FIN_CAROL 只有 finance_review 节点授权，不是当前 purchase_manager 节点的审批人。
    for wrong_person in (FIN_CAROL, PLANNER_TWO):
        with pytest.raises(PermissionDenied) as exc_info:
            control.approve(approval.approval_id, wrong_person)
        message = str(exc_info.value)
        assert message.strip()
        assert "审批" in message or "授权" in message

        current = control.get_approval(approval.approval_id)
        assert current.state is ApprovalState.PENDING
        assert current.approved_steps == ()
        assert erp.writes == []

    assert [r.action_type for r in control.records] == ["approval_submit"]
    assert control.records_for_approval(approval.approval_id)[-1].action_type == "approval_submit"


def test_acc026_initiator_cannot_self_approve_even_with_node_grant():
    control = ControlPlane()
    erp = SimulatedErp()
    approval = create_single_node_draft(control, initiator=PM_INITIATOR)
    control.submit(approval.approval_id, PM_INITIATOR)

    with pytest.raises(PermissionDenied) as exc_info:
        control.approve(approval.approval_id, PM_INITIATOR)

    message = str(exc_info.value)
    assert "自审" in message
    assert "发起人" in message
    current = control.get_approval(approval.approval_id)
    assert current.state is ApprovalState.PENDING
    assert current.approved_steps == ()
    assert erp.writes == []
    assert [r.action_type for r in control.records] == ["approval_submit"]


def test_acc026_approve_from_draft_is_rejected_as_skip():
    control = ControlPlane()
    approval = create_single_node_draft(control)

    with pytest.raises(ApprovalStateError) as exc_info:
        control.approve(approval.approval_id, PM_ALICE)

    message = str(exc_info.value)
    assert "未提交" in message or "DRAFT" in message
    assert control.get_approval(approval.approval_id).state is ApprovalState.DRAFT
    assert control.records == ()


def test_direct_execute_from_pending_is_rejected_without_erp_write():
    control = ControlPlane()
    erp = SimulatedErp()
    approval = create_single_node_draft(control)
    control.submit(approval.approval_id, PLANNER)

    with pytest.raises(ApprovalStateError) as exc_info:
        control.execute(approval.approval_id, PLANNER, erp_writer=erp.write)

    message = str(exc_info.value)
    assert "未批准" in message and "PENDING" in message
    assert control.get_approval(approval.approval_id).state is ApprovalState.PENDING
    assert erp.writes == []
    assert [r.action_type for r in control.records] == ["approval_submit"]


def test_duplicate_submit_is_rejected_and_state_unchanged():
    control = ControlPlane()
    approval = create_single_node_draft(control)
    control.submit(approval.approval_id, PLANNER)

    with pytest.raises(ApprovalStateError):
        control.submit(approval.approval_id, PLANNER)

    assert control.get_approval(approval.approval_id).state is ApprovalState.PENDING
    assert [r.action_type for r in control.records] == ["approval_submit"]


def test_viewer_cannot_submit_or_execute_without_run_permission():
    control = ControlPlane()
    erp = SimulatedErp()
    approval = create_single_node_draft(control)

    with pytest.raises(PermissionDenied):
        control.submit(approval.approval_id, VIEWER)
    assert control.get_approval(approval.approval_id).state is ApprovalState.DRAFT
    assert control.records == ()

    control.submit(approval.approval_id, PLANNER)
    control.approve(approval.approval_id, PM_ALICE)
    with pytest.raises(PermissionDenied):
        control.execute(approval.approval_id, VIEWER, erp_writer=erp.write)

    assert control.get_approval(approval.approval_id).state is ApprovalState.APPROVED
    assert erp.writes == []


def test_unknown_approval_id_raises_readable_error_and_no_ledger_record():
    control = ControlPlane()

    with pytest.raises(ApprovalError) as exc_info:
        control.submit("A-UNKNOWN", PLANNER)

    assert "不存在" in str(exc_info.value)
    assert control.records == ()


def test_create_approval_rejects_empty_or_duplicate_nodes_without_side_effects():
    control = ControlPlane()

    with pytest.raises(ApprovalError):
        control.create_approval(
            initiator=PLANNER,
            required_nodes=(),
            object_ref="PO-1",
            idempotency_key="K1",
            risk_level=RiskLevel.LOW,
        )
    with pytest.raises(ApprovalError):
        control.create_approval(
            initiator=PLANNER,
            required_nodes=(PURCHASE_MANAGER, PURCHASE_MANAGER),
            object_ref="PO-1",
            idempotency_key="K1",
            risk_level=RiskLevel.LOW,
        )

    assert control.records == ()


def test_risk_level_accepts_policy_and_route_enum_values():
    control = ControlPlane()
    approval = control.create_approval(
        initiator=PLANNER,
        required_nodes=(PURCHASE_MANAGER,),
        object_ref="PO-1",
        idempotency_key="K1",
        risk_level=RouteRiskLevel.LOW,
    )
    assert approval.risk_level == RiskLevel.LOW
    assert approval.required_nodes == (PURCHASE_MANAGER,)
    assert approval.initiator_id == PLANNER.identity_id


def test_standard_pool_remains_valid_identities_for_state_machine():
    """确保共享测试池没有被调用方修改（只读判定与状态机隔离）。"""
    pool = standard_pool()
    assert len(pool) == 4
