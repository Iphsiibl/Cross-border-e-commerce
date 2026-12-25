"""ACC-216：多审串行、任一驳回即停、修改数量重审与禁止自审。

依据：specs/assets/FR-029.yaml、FR-032.yaml、S-001 §8.2.11、§9.2.4、
§17 ACC-216；Q-014、Q-026、Q-074；ADR-0004。
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from access.scope import PermissionDenied
from supply.approval import ApprovalState, ApprovalStateError
from supply.dedup import SubmitStatus
from supply.orders import OrderInputError, OrderStateError, PoStatus
from supply.policy import ApprovalNode, RiskLevel

from erp_support import (
    FIN_CAROL,
    OBSERVATION,
    OUTSIDER,
    OWNER_DAVE,
    PLANNER,
    PM_ALICE,
    PM_INITIATOR,
    QTY,
    SCOPE,
    SUPPLIER_B,
    VIEWER,
    build_stack,
    create_po,
    make_approved_single_po,
    make_high_po,
    submit_draft,
)


def test_acc216_multi_approval_stays_pending_until_all_nodes_then_writes():
    order_service, execution, erp = build_stack()
    draft, po = make_high_po(order_service, execution, key="K-HIGH")

    assert po.total == Decimal("500001")
    assert po.risk_level is RiskLevel.HIGH
    assert po.required_approvers == (
        ApprovalNode.PURCHASE_MANAGER.value,
        ApprovalNode.FINANCE_REVIEW.value,
        ApprovalNode.OWNER.value,
    )
    control = execution.control

    submitted = execution.submit(po.po_id, PLANNER)
    assert submitted.state is ApprovalState.PENDING
    first = execution.approve(po.po_id, PM_ALICE)
    assert first.state is ApprovalState.PENDING
    assert first.current_node is ApprovalNode.FINANCE_REVIEW
    assert first.approved_by == ("pm-alice",)
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL
    assert erp.records == ()

    second = execution.approve(po.po_id, FIN_CAROL)
    assert second.state is ApprovalState.PENDING
    assert second.current_node is ApprovalNode.OWNER
    assert second.approved_by == ("pm-alice", "fin-carol")
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL
    assert erp.records == ()

    third = execution.approve(po.po_id, OWNER_DAVE)
    assert third.state is ApprovalState.APPROVED
    assert third.approved_by == ("pm-alice", "fin-carol", "owner-dave")
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL
    assert erp.records == ()

    receipt = execution.execute(po.po_id, PLANNER)

    assert receipt.status == "confirmed"
    assert receipt.po_id == po.po_id
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    assert order_service.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    assert control.get_approval(po.approval_id).state is ApprovalState.EXECUTED
    assert len(erp.orders_for_key("K-HIGH")) == 1
    record = erp.orders_for_key("K-HIGH")[0]
    assert record.qty == 1
    assert record.total == Decimal("500001")
    rows = control.records_for("K-HIGH")
    assert sum(row.action_type == "approval_approve" for row in rows) == 3
    erp_rows = [row for row in rows if row.action_type == "erp_write"]
    assert [row.outcome for row in erp_rows] == ["executed"]


def test_acc216_finance_reject_after_pm_approval_stops_before_owner_and_leaves_no_erp_record():
    order_service, execution, erp = build_stack()
    draft, po = make_high_po(order_service, execution, key="K-HIGH")
    execution.submit(po.po_id, PLANNER)
    execution.approve(po.po_id, PM_ALICE)
    control = execution.control

    rejected = execution.reject(po.po_id, FIN_CAROL)

    assert rejected.status is PoStatus.REJECTED
    assert rejected.intent_released is True
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.REJECTED
    approval = control.get_approval(po.approval_id)
    assert approval.state is ApprovalState.REJECTED
    assert approval.approved_by == ("pm-alice",)
    assert erp.records == ()
    assert order_service.erp_writes == 0

    rows = control.records_for("K-HIGH")
    assert [row.action_type for row in rows] == [
        "po_create",
        "approval_submit",
        "approval_approve",
        "approval_reject",
    ]
    assert sum(row.action_type == "approval_approve" for row in rows) == 1
    assert all(row.action_type != "erp_write" for row in rows)

    before = control.records
    with pytest.raises(ApprovalStateError):
        execution.approve(po.po_id, OWNER_DAVE)
    assert control.records == before
    assert control.get_approval(po.approval_id).state is ApprovalState.REJECTED
    assert erp.records == ()

    created = order_service.submit_draft(
        PLANNER,
        idempotency_key="K-NEW",
        quantity=1,
        sku="SKU-HIGH",
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert created.status is SubmitStatus.CREATED
    assert created.draft.draft_id != draft.draft_id


def test_acc216_approved_po_modify_quantity_returns_to_pending_and_requires_reapproval():
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")
    control = execution.control
    old_approval_id = po.approval_id
    records_before = control.records

    modified = execution.modify_po(po.po_id, PLANNER, quantity=300)

    assert modified.po_id == po.po_id
    assert modified.status is PoStatus.PENDING_APPROVAL
    assert modified.qty == 300
    assert modified.total == Decimal("6000")
    assert modified.idempotency_key == "K1"
    assert modified.draft_id == draft.draft_id
    new_approval_id = modified.approval_id
    assert new_approval_id != old_approval_id
    new_approval = control.get_approval(new_approval_id)
    assert new_approval.state is ApprovalState.DRAFT
    assert new_approval.object_ref == po.po_id
    assert new_approval.idempotency_key == "K1"
    assert new_approval.required_approvers == ("purchase_manager",)
    assert control.get_approval(old_approval_id).state is ApprovalState.APPROVED

    added = control.records[len(records_before):]
    assert [row.action_type for row in added] == ["po_modify"]
    assert added[0].object_ref == po.po_id
    assert added[0].outcome == "modified"
    assert added[0].approval_id == new_approval_id
    assert added[0].idempotency_key == "K1"

    # 未重新审批前不得执行 ERP。
    before_execute = control.records
    with pytest.raises(ApprovalStateError):
        execution.execute(po.po_id, PLANNER)
    assert erp.records == ()
    assert control.records == before_execute
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL

    assert execution.submit(po.po_id, PLANNER).state is ApprovalState.PENDING
    assert execution.approve(po.po_id, PM_ALICE).state is ApprovalState.APPROVED

    receipt = execution.execute(po.po_id, PLANNER)

    assert receipt.status == "confirmed"
    assert receipt.po_id == po.po_id
    assert receipt.approval_id == new_approval_id
    final = execution.get(po.po_id, identity=PLANNER)
    assert final.status is PoStatus.CONFIRMED
    assert final.qty == 300
    assert final.total == Decimal("6000")
    assert final.approval_id == new_approval_id
    assert final.erp_receipt == receipt
    assert control.get_approval(new_approval_id).state is ApprovalState.EXECUTED
    assert control.get_approval(old_approval_id).state is ApprovalState.APPROVED
    assert len(erp.records) == 1
    record = erp.orders_for_key("K1")[0]
    assert record.qty == 300
    assert record.total == Decimal("6000")
    assert record.approval_id == new_approval_id
    assert erp.write_calls == 1
    erp_rows = [
        row for row in control.records_for("K1") if row.action_type == "erp_write"
    ]
    assert [row.outcome for row in erp_rows] == ["executed"]
    assert erp_rows[0].approval_id == new_approval_id

    with pytest.raises(OrderStateError):
        execution.modify_po(po.po_id, PLANNER, quantity=400)
    assert erp.count_for_key("K1") == 1


def test_acc216_modify_recomputes_risk_and_approval_chain():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    control = execution.control

    modified = execution.modify_po(po.po_id, PLANNER, quantity=30000)

    assert modified.total == Decimal("600000")
    assert modified.risk_level is RiskLevel.HIGH
    assert modified.required_approvers == (
        ApprovalNode.PURCHASE_MANAGER.value,
        ApprovalNode.FINANCE_REVIEW.value,
        ApprovalNode.OWNER.value,
    )
    approval = control.get_approval(modified.approval_id)
    assert approval.required_nodes == (
        ApprovalNode.PURCHASE_MANAGER,
        ApprovalNode.FINANCE_REVIEW,
        ApprovalNode.OWNER,
    )

    execution.submit(po.po_id, PLANNER)
    execution.approve(po.po_id, PM_ALICE)
    with pytest.raises(ApprovalStateError):
        execution.execute(po.po_id, PLANNER)
    execution.approve(po.po_id, FIN_CAROL)
    execution.approve(po.po_id, OWNER_DAVE)
    receipt = execution.execute(po.po_id, PLANNER)
    assert receipt.status == "confirmed"
    assert erp.orders_for_key("K1")[0].total == Decimal("600000")
    assert erp.orders_for_key("K1")[0].qty == 30000


@pytest.mark.parametrize("bad_qty", [0, -1, True, "300", None])
def test_acc216_modify_quantity_rejects_invalid_values_without_changes(bad_qty):
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    control = execution.control
    before = control.records

    with pytest.raises(OrderInputError):
        execution.modify_po(po.po_id, PLANNER, quantity=bad_qty)

    view = execution.get(po.po_id, identity=PLANNER)
    assert view.qty == po.qty
    assert view.total == po.total
    assert view.approval_id == po.approval_id
    assert control.records == before
    assert erp.records == ()
    assert len(control.records) == len(before)


def test_acc216_modify_rejects_unapproved_in_flight_and_unauthorized_requests():
    order_service, execution, erp = build_stack()
    draft = submit_draft(order_service, key="K1")
    po = create_po(order_service, draft)
    control = execution.control

    with pytest.raises(OrderStateError):
        execution.modify_po(po.po_id, PLANNER, quantity=300)
    execution.submit(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        execution.modify_po(po.po_id, PLANNER, quantity=300)
    assert execution.get(po.po_id, identity=PLANNER).qty == QTY
    assert execution.get(po.po_id, identity=PLANNER).approval_id == po.approval_id

    execution.approve(po.po_id, PM_ALICE)
    with pytest.raises(PermissionDenied):
        execution.modify_po(po.po_id, VIEWER, quantity=300)
    with pytest.raises(PermissionDenied):
        execution.modify_po(po.po_id, OUTSIDER, quantity=300)

    order_service.claim_erp_write(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        execution.modify_po(po.po_id, PLANNER, quantity=300)

    assert execution.get(po.po_id, identity=PLANNER).qty == QTY
    assert execution.get(po.po_id, identity=PLANNER).total == po.total
    assert all(row.action_type != "po_modify" for row in control.records)
    assert erp.records == ()
    assert order_service.get(po.po_id, identity=PLANNER).erp_in_flight is True


def test_acc216_initiator_cannot_approve_own_submitted_po():
    order_service, execution, erp = build_stack()
    draft_result = order_service.submit_draft(
        PM_INITIATOR,
        idempotency_key="K-SELF",
        quantity=QTY,
        sku="SKU-SELF",
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert draft_result.status is SubmitStatus.CREATED
    po = order_service.create_po(
        draft_result.draft,
        PM_INITIATOR,
        supplier_id=SUPPLIER_B,
        unit_price=Decimal("20"),
        draft_supplier_id=SUPPLIER_B,
    )

    execution.submit(po.po_id, PM_INITIATOR)
    control = execution.control
    before = control.records

    with pytest.raises(PermissionDenied) as exc_info:
        execution.approve(po.po_id, PM_INITIATOR)
    assert "自审" in str(exc_info.value) or "发起人" in str(exc_info.value)

    approval = control.get_approval(po.approval_id)
    assert approval.state is ApprovalState.PENDING
    assert approval.approved_by == ()
    assert control.records == before
    assert all(row.action_type != "approval_approve" for row in control.records)

    assert execution.approve(po.po_id, PM_ALICE).state is ApprovalState.APPROVED
    receipt = execution.execute(po.po_id, PM_INITIATOR)
    assert receipt.status == "confirmed"
    assert execution.get(po.po_id, identity=PM_INITIATOR).status is PoStatus.CONFIRMED
    assert len(erp.orders_for_key("K-SELF")) == 1
