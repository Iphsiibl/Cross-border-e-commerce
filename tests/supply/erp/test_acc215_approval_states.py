"""ACC-215：审批结果与 ERP 回执驱动 PO 状态 confirmed / rejected / failed。

依据：specs/assets/FR-029.yaml、FR-028.yaml、S-001 §8.2.11、§17 ACC-215；
Q-014、Q-022、Q-026、Q-053、Q-173、Q-174；ADR-0004。
"""

from __future__ import annotations

import pytest

from supply.approval import ApprovalState, LedgerActionType
from supply.dedup import SubmitStatus
from supply.erp import (
    FAULT_REJECT,
    ErpRejectionDetail,
)
from supply.orders import OrderStateError, PoStatus

from erp_support import (
    OBSERVATION,
    PLANNER,
    PM_ALICE,
    QTY,
    SCOPE,
    SKU,
    SUPPLIER_B,
    build_stack,
    create_po,
    make_approved_single_po,
    submit_and_approve,
    submit_draft,
)


def test_acc215_single_approval_po_confirms_after_pm_approval_write():
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")

    approval = execution.control.get_approval(po.approval_id)
    assert approval.required_approvers == ("purchase_manager",)
    assert approval.state is ApprovalState.APPROVED
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL

    receipt = execution.execute(po.po_id, PLANNER)

    assert receipt.status == "confirmed"
    assert receipt.po_id == po.po_id
    assert receipt.approval_id == po.approval_id
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    assert order_service.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    assert execution.control.get_approval(po.approval_id).state is ApprovalState.EXECUTED
    assert len(erp.orders_for_key("K1")) == 1
    assert order_service.erp_writes == 1
    rows = [
        row
        for row in execution.control.records_for("K1")
        if row.action_type == LedgerActionType.ERP_WRITE.value
    ]
    assert [row.outcome for row in rows] == ["executed"]
    assert order_service.release_intent(po.po_id, PLANNER).released is False
    with pytest.raises(OrderStateError):
        execution.cancel(po.po_id, PLANNER)


def test_acc215_pm_rejected_po_sets_rejected_without_erp_record():
    order_service, execution, erp = build_stack()
    draft = submit_draft(order_service, key="K1")
    po = create_po(order_service, draft)
    execution.submit(po.po_id, PLANNER)

    rejected = execution.reject(po.po_id, PM_ALICE)

    assert rejected.status is PoStatus.REJECTED
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.REJECTED
    assert view.intent_released is True
    control = execution.control
    assert control.get_approval(po.approval_id).state is ApprovalState.REJECTED
    assert erp.records == ()
    assert order_service.erp_writes == 0

    rows = control.records_for("K1")
    assert [row.action_type for row in rows] == [
        LedgerActionType.PO_CREATE.value,
        LedgerActionType.APPROVAL_SUBMIT.value,
        LedgerActionType.APPROVAL_REJECT.value,
    ]
    assert rows[-1].outcome == "rejected"
    assert all(row.action_type != "erp_write" for row in rows)

    # 驳回后释放意图：新键可新建一份草稿，旧键重放不重建。
    created = order_service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert created.status is SubmitStatus.CREATED
    assert created.draft.draft_id != draft.draft_id
    replay = order_service.submit_draft(
        PLANNER,
        idempotency_key="K1",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert replay.status is SubmitStatus.EXISTING
    assert replay.draft == draft

    before = control.records
    with pytest.raises(OrderStateError):
        execution.execute(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=lambda f: "PO-2026-0001")
    assert erp.records == ()
    assert control.records == before
    assert control.get_approval(po.approval_id).state is ApprovalState.REJECTED


def test_acc215_erp_rejected_po_sets_failed_keeps_approval_and_rejection_receipt():
    order_service, execution, erp = build_stack()
    draft = submit_draft(order_service, key="K1")
    po = create_po(order_service, draft, supplier_id=SUPPLIER_B)
    submit_and_approve(execution, po.po_id)
    erp.fail_next(
        FAULT_REJECT,
        key="K1",
        message="模拟 ERP 明确拒绝：该供应商暂停供货",
    )

    receipt = execution.execute(po.po_id, PLANNER)

    assert receipt.status == "rejected"
    assert "暂停供货" in receipt.message
    assert isinstance(receipt.erp_result, ErpRejectionDetail)
    assert receipt.erp_result.reason_code == "erp_rejected"
    assert receipt.po_id == po.po_id
    assert receipt.approval_id == po.approval_id

    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.FAILED
    assert view.erp_receipt == receipt
    assert view.draft_id == draft.draft_id
    assert view.idempotency_key == "K1"

    control = execution.control
    approval = control.get_approval(po.approval_id)
    assert approval.state is ApprovalState.APPROVED
    assert approval.required_approvers == ("purchase_manager",)
    assert erp.records == ()
    assert order_service.erp_writes == 0
    rows = [
        row
        for row in control.records_for("K1")
        if row.action_type == LedgerActionType.ERP_WRITE.value
    ]
    assert [row.outcome for row in rows] == ["rejected"]

    replay = execution.execute(po.po_id, PLANNER)
    assert replay == receipt
    assert replay is receipt
    assert erp.records == ()
    rows_after = [
        row
        for row in control.records_for("K1")
        if row.action_type == LedgerActionType.ERP_WRITE.value
    ]
    assert [row.outcome for row in rows_after] == ["rejected", "duplicate"]
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
