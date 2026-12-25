"""T-309 边界：读取范围、执行权限、ERP 映射与模拟 ERP 输入校验。

依据：FR-028、FR-036、Q-005、Q-038、Q-074、Q-177；ADR-0001、ADR-0004。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from access.scope import MissingErpMapping, PermissionDenied
from supply.approval import ApprovalState
from supply.erp import (
    FAULT_UNKNOWN_BEFORE_COMMIT,
    ErpInputError,
    ErpReceiptUnknown,
    LocalSimulatedErp,
)
from supply.orders import OrderStateError, PoStatus

from erp_support import (
    BUYER,
    OUTSIDER,
    PLANNER,
    UNMAPPED,
    VIEWER,
    build_stack,
    make_approved_single_po,
    submit_draft,
    create_po,
)


def test_read_queries_respect_store_scope_and_read_permission():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")

    assert execution.get(po.po_id, identity=VIEWER) == po
    assert execution.get(po.po_id, identity=PLANNER) == po
    assert execution.get(po.po_id, identity=OUTSIDER) is None
    assert execution.get_by_key("K1", identity=PLANNER) == po
    assert execution.get_by_key("K1", identity=OUTSIDER) is None
    assert execution.get_by_approval(po.approval_id, identity=PLANNER) == po
    assert execution.get_by_approval(po.approval_id, identity=OUTSIDER) is None
    assert execution.orders_for(PLANNER) == (po,)
    assert execution.orders_for(OUTSIDER) == ()
    assert execution.orders_for(VIEWER) == (po,)
    assert erp.records == ()


def test_buyer_with_run_and_erp_mapping_can_execute_approved_po():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")

    receipt = execution.execute(po.po_id, BUYER)

    assert receipt.status == "confirmed"
    assert execution.get(po.po_id, identity=BUYER).status is PoStatus.CONFIRMED
    assert execution.control.get_approval(po.approval_id).state is ApprovalState.EXECUTED
    assert len(erp.orders_for_key("K1")) == 1


def test_missing_erp_mapping_stops_execution_without_erp_record():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    control = execution.control
    before = control.records

    with pytest.raises(MissingErpMapping):
        execution.execute(po.po_id, UNMAPPED)

    assert erp.records == ()
    assert order_service.erp_writes == 0
    assert control.records == before
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED


def test_read_rejects_missing_identity():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")

    with pytest.raises(PermissionDenied):
        execution.get(po.po_id, identity=None)
    assert erp.records == ()


def test_simulated_erp_rejects_empty_master_configuration_and_invalid_faults():
    with pytest.raises(ErpInputError):
        LocalSimulatedErp(master_suppliers="SUP-B")  # type: ignore[arg-type]
    with pytest.raises(ErpInputError):
        LocalSimulatedErp(master_suppliers=("",))

    erp = LocalSimulatedErp()
    with pytest.raises(ErpInputError):
        erp.fail_next("not-a-mode")
    with pytest.raises(ErpInputError):
        erp.fail_next(FAULT_UNKNOWN_BEFORE_COMMIT, key="   ")
    assert erp.records == ()


def test_simulated_erp_rejects_malformed_order_payload():
    erp = LocalSimulatedErp()
    order_service, _, _ = build_stack()
    draft = submit_draft(order_service, key="K1")
    po = create_po(order_service, draft)

    bad_supplier = replace(po, supplier_id="  ")
    with pytest.raises(ErpInputError):
        erp.write_order(bad_supplier)
    bad_key = replace(po, idempotency_key="")
    with pytest.raises(ErpInputError):
        erp.write_order(bad_key)
    assert erp.records == ()


def test_execute_rejects_cancelled_po_via_facade_and_guard():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    execution.cancel(po.po_id, PLANNER)

    with pytest.raises(OrderStateError):
        execution.execute(po.po_id, PLANNER)
    assert erp.records == ()


def test_reconcile_requires_pending_unknown_receipt():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")

    with pytest.raises(OrderStateError):
        execution.reconcile(po.po_id, PLANNER)

    assert erp.records == ()
    assert execution.control.records_for("K1")[-1].action_type == "approval_approve"


def test_receipt_unknown_is_distinct_and_carries_readable_message():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    erp.fail_next(
        FAULT_UNKNOWN_BEFORE_COMMIT, key="K1", message="模拟 ERP 超时，等待同键核查"
    )

    with pytest.raises(ErpReceiptUnknown) as exc_info:
        execution.execute(po.po_id, PLANNER)

    assert isinstance(exc_info.value, ErpReceiptUnknown)
    assert "同键" in str(exc_info.value) or "超时" in str(exc_info.value)
    assert erp.records == ()
    assert execution.control.get_approval(po.approval_id).state is ApprovalState.APPROVED
