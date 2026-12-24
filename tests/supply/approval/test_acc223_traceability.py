"""ACC-223：按幂等键追溯从判定到执行的全部账本记录，deny 付款同样留痕。

依据：specs/assets/FR-033.yaml、S-001 §8.2.15、§14.1.2、Q-007、Q-027。
覆盖正常查询、审批引用一致性、deny 付款、停止动作与空键边界。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from supply.approval import (
    ControlPlane,
    LedgerActionType,
    LedgerOutcome,
)
from supply.policy import (
    ActionIntent,
    ActionType,
    ApprovalNode,
    PolicyOutcome,
    RiskLevel,
    decide_action_policy,
)

from approval_support import execution_registry
from approval_support import PLANNER, PM_ALICE, SimulatedErp, standard_pool, stepping_clock

PURCHASE_MANAGER = ApprovalNode.PURCHASE_MANAGER


def test_acc223_query_by_idempotency_key_returns_full_trace_from_decision_to_execution():
    control = ControlPlane(clock=stepping_clock(), erp_registry=execution_registry())
    erp = SimulatedErp()

    intent = ActionIntent(ActionType.WRITE, Decimal("4800"), idempotency_key="K1")
    decision = decide_action_policy(intent, initiator=PLANNER, approvers=standard_pool())
    assert decision.outcome is PolicyOutcome.APPROVAL

    control.record_policy_decision(intent, decision, object_ref="SKU-001")
    control.record_action(
        LedgerActionType.REPLENISHMENT_CALC,
        object_ref="RUN-001",
        risk_level=decision.risk_level,
        outcome=LedgerOutcome.SUCCESS,
        idempotency_key="K1",
    )
    approval = control.create_approval(
        initiator=PLANNER,
        scope="STORE-A",
        required_nodes=(PURCHASE_MANAGER,),
        object_ref="PO-2026-0001",
        idempotency_key="K1",
        risk_level=decision.risk_level,
    )
    assert approval.intent_id == "PO-2026-0001"
    control.record_action(
        LedgerActionType.PO_CREATE,
        object_ref="PO-2026-0001",
        risk_level=decision.risk_level,
        outcome=LedgerOutcome.SUCCESS,
        approval_id=approval.approval_id,
        idempotency_key="K1",
    )
    # 另一幂等键的动作穿插写入，验证按 K1 过滤不混入。
    control.record_action(
        LedgerActionType.REPLENISHMENT_CALC,
        object_ref="RUN-002",
        risk_level=RiskLevel.LOW,
        outcome=LedgerOutcome.SUCCESS,
        idempotency_key="K2",
    )
    control.submit(approval.approval_id, PLANNER)
    control.approve(approval.approval_id, PM_ALICE)
    control.execute(approval.approval_id, PLANNER, erp_writer=erp.write)

    trace = control.records_for("K1")
    assert [record.action_type for record in trace] == [
        "write",
        "replenishment_calc",
        "po_create",
        "approval_submit",
        "approval_approve",
        "erp_write",
    ]
    assert all(record.idempotency_key == "K1" for record in trace)
    assert all(record.policy_version == "supply_route_v1.0" for record in trace)
    assert [record.outcome for record in trace] == [
        "approval",
        "success",
        "success",
        "submitted",
        "approved",
        "executed",
    ]
    timestamps = [record.created_at for record in trace]
    assert timestamps == sorted(timestamps)
    assert all(isinstance(record.created_at, datetime) for record in trace)

    # 审批引用与审批单一致：所有关联审批的记录都指向同一个 approval_id。
    approval_linked = [record for record in trace if record.approval_id is not None]
    assert {record.approval_id for record in approval_linked} == {approval.approval_id}
    assert [record.action_type for record in approval_linked] == [
        "po_create",
        "approval_submit",
        "approval_approve",
        "erp_write",
    ]
    form = control.get_approval(approval.approval_id)
    assert form.state.value == "EXECUTED"
    assert form.intent_id == "PO-2026-0001"

    # 按审批引用也能回溯同一组记录。
    by_approval = control.records_for_approval(approval.approval_id)
    assert by_approval == tuple(approval_linked)

    # 另一幂等键只返回自己的记录。
    assert [record.object_ref for record in control.records_for("K2")] == ["RUN-002"]


def test_acc223_denied_payment_intent_is_recorded_with_outcome_deny():
    control = ControlPlane(clock=stepping_clock())
    intent = ActionIntent(ActionType.PAYMENT, Decimal("100"), idempotency_key="K-PAY")
    decision = decide_action_policy(intent)
    assert decision.outcome is PolicyOutcome.DENY

    control.record_policy_decision(intent, decision, object_ref="PAYREQ-001")

    records = control.records_for("K-PAY")
    assert len(records) == 1
    record = records[0]
    assert record.action_type == "payment"
    assert record.object_ref == "PAYREQ-001"
    assert record.risk_level == "low"
    assert record.outcome == "deny"
    assert record.approval_id is None
    assert record.idempotency_key == "K-PAY"
    assert record.policy_version == "supply_route_v1.0"
    assert record.created_at.tzinfo is not None


def test_denied_payment_intent_without_key_is_still_recorded():
    control = ControlPlane()
    intent = ActionIntent(ActionType.PAYMENT, Decimal("100"))
    decision = decide_action_policy(intent)
    control.record_policy_decision(intent, decision, object_ref="PAYREQ-002")

    records = control.records
    assert len(records) == 1
    assert records[0].action_type == "payment"
    assert records[0].outcome == "deny"
    assert records[0].idempotency_key is None
    assert records[0].policy_version == "supply_route_v1.0"


def test_stopped_write_decision_is_also_recorded_with_stop_outcome():
    control = ControlPlane()
    intent = ActionIntent(ActionType.WRITE, None, idempotency_key="K-STOP")
    decision = decide_action_policy(intent, initiator=PLANNER, approvers=standard_pool())
    assert decision.outcome is None and decision.stopped

    control.record_policy_decision(intent, decision, object_ref="SKU-NO-AMOUNT")

    records = control.records_for("K-STOP")
    assert len(records) == 1
    assert records[0].action_type == "write"
    assert records[0].outcome == "stop"
    assert records[0].risk_level is None
    assert records[0].object_ref == "SKU-NO-AMOUNT"
    assert records[0].policy_version == "supply_route_v1.0"


def test_unknown_or_blank_key_query_returns_empty_without_side_effects():
    control = ControlPlane()
    control.record_policy_decision(
        ActionIntent(ActionType.PAYMENT, Decimal("100"), idempotency_key="K-ONLY"),
        decide_action_policy(ActionIntent(ActionType.PAYMENT, Decimal("100"), idempotency_key="K-ONLY")),
        object_ref="PAYREQ-003",
    )
    snapshot = control.records

    assert control.records_for("K-UNKNOWN") == ()
    assert control.records_for("") == ()
    assert control.records_for("   ") == ()
    assert control.records_for(None) == ()
    assert control.records_for_approval("A-UNKNOWN") == ()
    assert control.records_for_approval("") == ()
    assert control.records == snapshot
    assert len(control.records) == 1
