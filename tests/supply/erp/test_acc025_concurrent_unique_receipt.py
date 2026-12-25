"""ACC-025：同键并发仅一次模拟写入、唯一回执与四条重复调用记录。

依据：specs/assets/FR-028.yaml、FR-033.yaml、S-001 §9.2.7、§17 ACC-025；
Q-026、Q-028、Q-053、Q-081、Q-174、Q-177；ADR-0004。
"""

from __future__ import annotations

import pytest

from supply.approval import (
    ApprovalState,
    LedgerActionType,
    LedgerOutcome,
)
from supply.dedup import SubmitStatus
from supply.erp import (
    ERP_WRITE_UNKNOWN_OUTCOME,
    FAULT_UNKNOWN_AFTER_COMMIT,
    FAULT_UNKNOWN_BEFORE_COMMIT,
    ErpReceipt,
    ErpReceiptUnknown,
)
from supply.orders import OrderStateError, PoStatus

from erp_support import (
    OBSERVATION,
    PLANNER,
    QTY,
    SCOPE,
    SKU,
    build_stack,
    make_approved_single_po,
    run_concurrently,
)


def test_acc025_five_concurrent_same_key_writes_yield_one_erp_po_and_unique_receipt():
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")

    actions = [lambda: execution.execute(po.po_id, PLANNER) for _ in range(5)]
    results, errors = run_concurrently(actions)

    assert errors == [None] * 5
    assert all(isinstance(receipt, ErpReceipt) for receipt in results)
    assert all(receipt == results[0] for receipt in results)
    assert all(receipt.status == "confirmed" for receipt in results)
    assert {receipt.po_id for receipt in results} == {"PO-2026-0001"}
    assert {receipt.approval_id for receipt in results} == {po.approval_id}
    assert len({id(receipt) for receipt in results}) == 1

    assert len(erp.orders_for_key("K1")) == 1
    assert erp.orders_for_key("K1")[0].po_no == "PO-2026-0001"
    assert erp.write_calls == 1
    assert len(erp.records) == 1
    assert order_service.erp_writes == 1

    control = execution.control
    rows = [
        row
        for row in control.records_for("K1")
        if row.action_type == LedgerActionType.ERP_WRITE.value
    ]
    assert len(rows) == 5
    executed = [row for row in rows if row.outcome == LedgerOutcome.EXECUTED.value]
    duplicates = [row for row in rows if row.outcome == LedgerOutcome.DUPLICATE.value]
    assert len(executed) == 1
    assert len(duplicates) == 4
    assert rows[0].outcome == LedgerOutcome.EXECUTED.value
    for row in rows:
        assert row.object_ref == po.po_id
        assert row.approval_id == po.approval_id
        assert row.idempotency_key == "K1"
        assert row.risk_level is po.risk_level
        assert row.policy_version == "supply_route_v1.0"

    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.CONFIRMED
    assert view.erp_receipt == results[0]
    assert view.erp_receipt.po_id == po.po_id
    assert view.draft_id == draft.draft_id
    assert view.idempotency_key == draft.idempotency_key == "K1"
    assert control.get_approval(po.approval_id).state is ApprovalState.EXECUTED
    assert execution.get_by_key("K1", identity=PLANNER).po_id == po.po_id

    # 回执与意图绑定：写入成功后不释放意图。
    assert order_service.release_intent(po.po_id, PLANNER).released is False
    blocked = order_service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert blocked.status is SubmitStatus.DUPLICATE_INTENT
    assert order_service.drafts.count(identity=PLANNER) == 1


def test_acc025_unknown_receipt_after_commit_keeps_approval_unexecuted_and_reconciles_same_key():
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")
    erp.fail_next(
        FAULT_UNKNOWN_AFTER_COMMIT,
        key="K1",
        message="模拟 ERP 回执超时，结果不明",
    )

    with pytest.raises(ErpReceiptUnknown) as exc_info:
        execution.execute(po.po_id, PLANNER)
    assert "回执" in str(exc_info.value) or "超时" in str(exc_info.value)

    control = execution.control
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.PENDING_APPROVAL
    assert base.erp_in_flight is True
    assert base.erp_receipt is None
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.PENDING_APPROVAL
    assert view.erp_receipt is None

    # 回执不明时 ERP 可能已落库：不能标已执行，也不能释放采购意图。
    assert len(erp.orders_for_key("K1")) == 1
    assert erp.write_calls == 1
    rows = [
        row
        for row in control.records_for("K1")
        if row.action_type == LedgerActionType.ERP_WRITE.value
    ]
    assert [row.outcome for row in rows] == [ERP_WRITE_UNKNOWN_OUTCOME]
    assert all(
        row.outcome not in (LedgerOutcome.SUCCESS.value, LedgerOutcome.EXECUTED.value)
        for row in rows
    )

    released = order_service.release_intent(po.po_id, PLANNER)
    assert released.released is False
    assert "在途" in released.message or "有效" in released.message
    with pytest.raises(OrderStateError):
        order_service.drafts.release_intent(
            sku=SKU,
            observation_date=OBSERVATION,
            scope=SCOPE,
            draft_id=draft.draft_id,
        )
    blocked = order_service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert blocked.status is SubmitStatus.DUPLICATE_INTENT
    assert order_service.drafts.count(identity=PLANNER) == 1

    receipt = execution.reconcile(po.po_id, PLANNER)

    assert receipt.status == "confirmed"
    assert receipt.po_id == po.po_id
    assert len(erp.orders_for_key("K1")) == 1
    assert erp.write_calls == 1
    assert control.get_approval(po.approval_id).state is ApprovalState.EXECUTED
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    base_after = order_service.get(po.po_id, identity=PLANNER)
    assert base_after.status is PoStatus.CONFIRMED
    assert base_after.erp_in_flight is False
    assert order_service.erp_writes == 1

    rows_after = [
        row
        for row in control.records_for("K1")
        if row.action_type == LedgerActionType.ERP_WRITE.value
    ]
    assert [row.outcome for row in rows_after] == [
        ERP_WRITE_UNKNOWN_OUTCOME,
        LedgerOutcome.EXECUTED.value,
    ]
    assert sum(
        row.outcome == LedgerOutcome.EXECUTED.value for row in rows_after
    ) == 1


def test_acc025_unknown_receipt_before_commit_retries_same_key_once():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    erp.fail_next(
        FAULT_UNKNOWN_BEFORE_COMMIT,
        key="K1",
        message="模拟 ERP 连接超时，未确认写入",
    )

    with pytest.raises(ErpReceiptUnknown):
        execution.execute(po.po_id, PLANNER)

    control = execution.control
    assert erp.records == ()
    assert len(erp.orders_for_key("K1")) == 0
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert order_service.get(po.po_id, identity=PLANNER).erp_in_flight is True

    receipt = execution.reconcile(po.po_id, PLANNER)

    assert receipt.status == "confirmed"
    assert receipt.po_id == po.po_id
    assert erp.count_for_key("K1") == 1
    assert erp.write_calls == 2
    assert len(erp.records) == 1
    assert order_service.erp_writes == 1
    assert control.get_approval(po.approval_id).state is ApprovalState.EXECUTED
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    assert order_service.get(po.po_id, identity=PLANNER).erp_in_flight is False

    rows = [
        row
        for row in control.records_for("K1")
        if row.action_type == LedgerActionType.ERP_WRITE.value
    ]
    assert [row.outcome for row in rows] == [
        ERP_WRITE_UNKNOWN_OUTCOME,
        LedgerOutcome.EXECUTED.value,
    ]
