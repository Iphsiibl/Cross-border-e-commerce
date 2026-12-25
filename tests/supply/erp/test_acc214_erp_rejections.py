"""ACC-214：ERP 拒绝回执、failed 状态、数量 0 与未批准写入边界。

依据：specs/assets/FR-028.yaml、FR-029.yaml、S-001 §8.2.10、§17 ACC-214；
Q-005、Q-022、Q-026、Q-173、Q-177；ADR-0004。
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from access.scope import PermissionDenied
from supply.approval import (
    ApprovalState,
    ApprovalStateError,
    LedgerActionType,
    LedgerOutcome,
)
from supply.erp import (
    ErpInputError,
    ErpRejected,
    ErpRejectionDetail,
)
from supply.orders import OrderStateError, PoStatus

from erp_support import (
    OUTSIDER,
    PLANNER,
    SUPPLIER_B,
    SUPPLIER_X,
    VIEWER,
    build_stack,
    create_po,
    make_approved_single_po,
    submit_and_approve,
    submit_draft,
)


def test_acc214_supplier_not_in_master_gives_rejected_receipt_and_failed_po():
    order_service, execution, erp = build_stack()
    draft = submit_draft(order_service, key="K1")
    po = create_po(
        order_service,
        draft,
        supplier_id=SUPPLIER_X,
        draft_supplier_id=SUPPLIER_X,
    )
    submit_and_approve(execution, po.po_id)

    receipt = execution.execute(po.po_id, PLANNER)

    assert receipt.status == "rejected"
    assert receipt.po_id == po.po_id
    assert receipt.approval_id == po.approval_id
    assert "SUP-X" in receipt.message
    assert isinstance(receipt.erp_result, ErpRejectionDetail)
    assert receipt.erp_result.reason_code == "supplier_not_in_master"
    assert receipt.erp_result.supplier_id == SUPPLIER_X
    assert receipt.erp_result.idempotency_key == "K1"

    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.FAILED
    assert view.erp_receipt == receipt
    assert view.idempotency_key == "K1"
    assert view.draft_id == draft.draft_id

    # 保留原审批，不标已执行；ERP 无记录。
    control = execution.control
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert erp.records == ()
    assert erp.orders_for_key("K1") == ()
    assert order_service.erp_writes == 0

    rows = [
        row
        for row in control.records_for("K1")
        if row.action_type == LedgerActionType.ERP_WRITE.value
    ]
    assert [row.outcome for row in rows] == [LedgerOutcome.REJECTED.value]
    assert rows[0].object_ref == po.po_id
    assert rows[0].approval_id == po.approval_id
    assert rows[0].idempotency_key == "K1"
    assert rows[0].policy_version == "supply_route_v1.0"
    assert not any(
        row.outcome in (LedgerOutcome.SUCCESS.value, LedgerOutcome.EXECUTED.value)
        for row in rows
    )

    # 同键重复调用复用拒绝回执并单独留痕，不重新写入 ERP。
    replay = execution.execute(po.po_id, PLANNER)
    assert replay == receipt
    assert replay is receipt
    rows_after = [
        row
        for row in control.records_for("K1")
        if row.action_type == LedgerActionType.ERP_WRITE.value
    ]
    assert [row.outcome for row in rows_after] == [
        LedgerOutcome.REJECTED.value,
        LedgerOutcome.DUPLICATE.value,
    ]
    assert erp.records == ()
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED

    # 本服务执行层视图与入口按 failed 终态语义处理：execution.cancel/modify
    # 被拦截、order_service.release_intent 不释放、本服务不再写 ERP；上游
    # order_service.cancel_po/reject_po 与两个受控写入入口仍可绕过基础状态，
    # 见 tests/supply/erp/test_upstream_gaps.py 的显式缺口固定。
    with pytest.raises(OrderStateError):
        execution.cancel(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        execution.modify_po(po.po_id, PLANNER, quantity=300)
    assert order_service.release_intent(po.po_id, PLANNER).released is False
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.FAILED
    assert all(row.action_type != "po_cancel" for row in control.records)


def test_acc214_zero_quantity_po_write_is_rejected_without_erp_record():
    order_service, execution, erp = build_stack()
    draft = submit_draft(order_service, key="K1")
    po = create_po(order_service, draft, supplier_id=SUPPLIER_B)

    for invalid_qty in (0, -1):
        zero_po = replace(po, qty=invalid_qty, total=Decimal("0"))
        with pytest.raises(ErpRejected) as exc_info:
            erp.write_order(zero_po)
        assert exc_info.value.reason_code == "invalid_quantity"
        assert "数量" in str(exc_info.value)
        assert exc_info.value.detail.idempotency_key == "K1"

    assert erp.records == ()
    assert erp.orders_for_key("K1") == ()
    assert erp.write_calls == 2
    assert order_service.erp_writes == 0


@pytest.mark.parametrize("bad_qty", ["240", 240.0, True, None])
def test_acc214_non_integer_quantity_is_rejected_as_input_error(bad_qty):
    order_service, _, erp = build_stack()
    draft = submit_draft(order_service, key="K1")
    po = create_po(order_service, draft)

    with pytest.raises(ErpInputError):
        erp.write_order(replace(po, qty=bad_qty))

    assert erp.records == ()
    assert erp.orders_for_key("K1") == ()


def test_acc214_pending_po_write_is_rejected_and_erp_stays_empty():
    order_service, execution, erp = build_stack()
    draft = submit_draft(order_service, key="K1")
    po = create_po(order_service, draft)
    execution.submit(po.po_id, PLANNER)

    control = execution.control
    before = control.records
    assert control.get_approval(po.approval_id).state is ApprovalState.PENDING

    with pytest.raises(ApprovalStateError) as exc_info:
        execution.execute(po.po_id, PLANNER)
    assert "未批准" in str(exc_info.value) or "PENDING" in str(exc_info.value)

    assert erp.records == ()
    assert erp.write_calls == 0
    assert order_service.erp_writes == 0
    assert control.records == before
    assert all(row.action_type != "erp_write" for row in control.records)
    assert control.get_approval(po.approval_id).state is ApprovalState.PENDING
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.PENDING_APPROVAL
    assert view.erp_receipt is None
    assert order_service.get(po.po_id, identity=PLANNER).erp_in_flight is False


def test_acc214_draft_po_write_is_rejected_and_erp_stays_empty():
    order_service, execution, erp = build_stack()
    draft = submit_draft(order_service, key="K1")
    po = create_po(order_service, draft)

    control = execution.control
    before = control.records
    assert control.get_approval(po.approval_id).state is ApprovalState.DRAFT

    with pytest.raises(ApprovalStateError):
        execution.execute(po.po_id, PLANNER)

    assert erp.records == ()
    assert erp.write_calls == 0
    assert order_service.erp_writes == 0
    assert control.records == before
    assert control.get_approval(po.approval_id).state is ApprovalState.DRAFT


def test_fr028_unauthorized_execute_is_rejected_without_erp_record():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")

    control = execution.control
    before = control.records
    for actor in (VIEWER, OUTSIDER, None):
        with pytest.raises(PermissionDenied):
            execution.execute(po.po_id, actor)

    assert erp.records == ()
    assert erp.write_calls == 0
    assert order_service.erp_writes == 0
    assert control.records == before
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL
