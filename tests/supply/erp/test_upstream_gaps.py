"""Q-212、Q-213 原缺口 A～F 的契约回归，保留上游直接调用路径。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from decimal import Decimal

import pytest

from supply.approval import ApprovalState, ApprovalStateError, LedgerOutcome
from supply.dedup import SubmitStatus
from supply.erp import FAULT_REJECT, FAULT_UNKNOWN_AFTER_COMMIT, ErpReceiptUnknown
from supply.orders import OrderStateError, PoStatus

from erp_support import (
    FIN_CAROL,
    OBSERVATION,
    PLANNER,
    PM_ALICE,
    QTY,
    SCOPE,
    SKU,
    build_stack,
    make_approved_single_po,
)


def _submit_new_key(order_service, key: str = "K2"):
    return order_service.submit_draft(
        PLANNER,
        idempotency_key=key,
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )


def test_modified_reject_syncs_upstream_rejected_and_releases_intent():
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")
    modified = execution.modify_po(po.po_id, PLANNER, quantity=300)
    new_approval_id = modified.approval_id
    execution.submit(po.po_id, PLANNER)

    rejected = execution.reject(po.po_id, PM_ALICE)

    assert rejected.status is PoStatus.REJECTED
    assert rejected.approval_id == new_approval_id
    assert rejected.intent_released is True

    control = execution.control
    assert control.get_approval(new_approval_id).state is ApprovalState.REJECTED
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.REJECTED
    assert base.intent_released is True
    assert base == rejected
    assert erp.records == ()
    assert order_service.erp_writes == 0

    rows = control.records_for("K1")
    assert [row.action_type for row in rows] == [
        "po_create",
        "approval_submit",
        "approval_approve",
        "po_modify",
        "approval_submit",
        "approval_reject",
    ]
    rejected_approvals = {
        row.approval_id for row in rows if row.action_type == "approval_reject"
    }
    assert rejected_approvals == {new_approval_id}

    created = _submit_new_key(order_service, key="K2")
    assert created.status is SubmitStatus.CREATED
    assert created.draft.draft_id != draft.draft_id
    replay = _submit_new_key(order_service, key="K1")
    assert replay.status is SubmitStatus.EXISTING


def test_modified_reject_cross_chain_actor_syncs_current_chain():
    """修复前缺口 E：原审批链不含当前驳回节点时，基础状态仍 pending。"""
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    modified = execution.modify_po(po.po_id, PLANNER, quantity=30000)
    new_approval_id = modified.approval_id
    execution.submit(po.po_id, PLANNER)
    execution.approve(po.po_id, PM_ALICE)
    control = execution.control

    rejected = execution.reject(po.po_id, FIN_CAROL)

    assert rejected.status is PoStatus.REJECTED
    assert rejected.approval_id == new_approval_id
    assert rejected.intent_released is True
    assert control.get_approval(new_approval_id).state is ApprovalState.REJECTED
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base == rejected
    assert [r.approval_id for r in control.records if r.action_type == "approval_reject"] == [new_approval_id]
    assert _submit_new_key(order_service).status is SubmitStatus.CREATED
    assert order_service.drafts.count(identity=PLANNER) == 2
    assert erp.records == ()


def test_unmodified_confirmed_upstream_cancel_and_release_are_rejected():
    """对照：未修改的确认单上游已同步，cancel_po 与意图释放均被拒。"""
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")

    receipt = execution.execute(po.po_id, PLANNER)

    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.CONFIRMED
    assert base.erp_receipt == receipt
    assert order_service.erp_writes == 1

    control = execution.control
    before = control.records
    with pytest.raises(OrderStateError):
        order_service.cancel_po(po.po_id, PLANNER, reason="已确认单不应取消")
    assert control.records == before
    assert all(row.action_type != "po_cancel" for row in control.records)
    assert order_service.release_intent(po.po_id, PLANNER).released is False
    blocked = _submit_new_key(order_service, key="K2")
    assert blocked.status is SubmitStatus.DUPLICATE_INTENT
    assert order_service.drafts.count(identity=PLANNER) == 1


def test_modified_confirmed_upstream_cancel_is_blocked():
    """修复前缺口 D：修改后成功写入，上游基础 PO 未同步 confirmed。"""
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")
    modified = execution.modify_po(po.po_id, PLANNER, quantity=300)
    new_approval_id = modified.approval_id
    execution.submit(po.po_id, PLANNER)
    execution.approve(po.po_id, PM_ALICE)

    receipt = execution.execute(po.po_id, PLANNER)

    assert receipt.status == "confirmed"
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    assert execution.control.get_approval(new_approval_id).state is (
        ApprovalState.EXECUTED
    )
    assert len(erp.records) == 1

    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.CONFIRMED
    assert base.erp_receipt is receipt
    assert order_service.erp_writes == 1
    assert base.qty == 300
    assert base.approval_id == new_approval_id

    with pytest.raises(OrderStateError):
        execution.cancel(po.po_id, PLANNER)
    assert order_service.release_intent(po.po_id, PLANNER).released is False

    before = execution.control.records
    with pytest.raises(OrderStateError):
        order_service.cancel_po(po.po_id, PLANNER, reason="复核缺口 D")
    assert execution.control.records == before
    assert order_service.get(po.po_id, identity=PLANNER) == base
    assert execution.get(po.po_id, identity=PLANNER) == base
    assert _submit_new_key(order_service).status is SubmitStatus.DUPLICATE_INTENT
    assert _submit_new_key(order_service, "K1").draft == draft


def test_modified_confirmed_upstream_reject_is_blocked():
    """修复前缺口 D：修改后确认单经上游 reject_po 仍可释放意图并新建草稿。"""
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")
    modified = execution.modify_po(po.po_id, PLANNER, quantity=300)
    new_approval_id = modified.approval_id
    execution.submit(po.po_id, PLANNER)
    execution.approve(po.po_id, PM_ALICE)
    receipt = execution.execute(po.po_id, PLANNER)
    assert receipt.status == "confirmed"
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    control = execution.control
    assert control.get_approval(new_approval_id).state is ApprovalState.EXECUTED
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert order_service.get(po.po_id, identity=PLANNER).status is (
        PoStatus.CONFIRMED
    )
    assert order_service.release_intent(po.po_id, PLANNER).released is False

    before = control.records
    with pytest.raises(OrderStateError):
        order_service.reject_po(po.po_id, PM_ALICE)
    assert control.records == before
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert control.get_approval(new_approval_id).state is ApprovalState.EXECUTED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.CONFIRMED
    assert not base.intent_released
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.CONFIRMED
    assert view.erp_receipt == receipt
    assert len(erp.records) == 1

    assert _submit_new_key(order_service).status is SubmitStatus.DUPLICATE_INTENT
    assert _submit_new_key(order_service, "K1").draft == draft


@pytest.mark.parametrize("upstream_action", ["cancel_po", "reject_po"])
def test_failed_po_upstream_release_intent_gap(upstream_action):
    """修复前缺口 C：failed 单经上游 cancel_po/reject_po 可释放意图并新建草稿。"""
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")
    erp.fail_next(FAULT_REJECT, key="K1", message="模拟 ERP 明确拒绝")
    rejected = execution.execute(po.po_id, PLANNER)
    assert rejected.status == "rejected"
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.FAILED
    control = execution.control
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert order_service.get(po.po_id, identity=PLANNER).status is (
        PoStatus.FAILED
    )
    assert order_service.release_intent(po.po_id, PLANNER).released is False
    assert erp.records == ()

    with pytest.raises(OrderStateError):
        execution.cancel(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        execution.reject(po.po_id, PM_ALICE)

    before = control.records
    with pytest.raises(OrderStateError):
        if upstream_action == "cancel_po":
            order_service.cancel_po(po.po_id, PLANNER, reason="复核缺口 C")
        else:
            order_service.reject_po(po.po_id, PM_ALICE)
    assert control.records == before
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.FAILED
    assert not base.intent_released
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.FAILED
    assert view.erp_receipt is rejected
    assert view == base
    assert erp.records == ()
    assert _submit_new_key(order_service).status is SubmitStatus.DUPLICATE_INTENT
    assert _submit_new_key(order_service, "K1").draft == draft


def test_modified_cancelled_reapproved_new_approval_cannot_bypass_guard():
    """修复前缺口 A：修改后取消再批准的新审批经 control.execute 可写入。"""
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    modified = execution.modify_po(po.po_id, PLANNER, quantity=300)
    new_approval_id = modified.approval_id
    control = execution.control

    cancelled = execution.cancel(po.po_id, PLANNER)
    assert cancelled.status is PoStatus.CANCELLED
    execution.submit(po.po_id, PLANNER)
    execution.approve(po.po_id, PM_ALICE)
    assert control.get_approval(new_approval_id).state is ApprovalState.APPROVED

    before = control.records
    with pytest.raises(OrderStateError):
        execution.execute(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        control.execute(
            po.approval_id, PLANNER, erp_writer=lambda form: "PO-2026-0001"
        )
    with pytest.raises(OrderStateError):
        order_service.execute_approved(
            po.po_id, PLANNER, erp_writer=lambda form: "PO-2026-0001"
        )
    assert control.records == before
    assert erp.records == ()

    def writer(form):
        view = execution.get(po.po_id, identity=PLANNER)
        return erp.write_order(view, form)

    with pytest.raises(OrderStateError):
        control.execute(new_approval_id, PLANNER, erp_writer=writer)
    assert control.records == before
    assert control.get_approval(new_approval_id).state is ApprovalState.APPROVED
    assert erp.orders_for_key("K1") == ()
    assert order_service.get(po.po_id, identity=PLANNER).status is PoStatus.CANCELLED
    assert order_service.erp_writes == 0
    erp_rows = [
        row
        for row in control.records_for("K1")
        if row.action_type == "erp_write"
    ]
    assert erp_rows == []


@pytest.mark.parametrize("entry", ["control_execute_old", "execute_approved"])
def test_modified_old_approval_reference_cannot_write_old_quantity(entry):
    """修复前缺口 B：修改后用旧审批引用经两个受控入口按旧数量写入。"""
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    modified = execution.modify_po(po.po_id, PLANNER, quantity=300)
    assert modified.status is PoStatus.PENDING_APPROVAL
    assert modified.qty == 300
    control = execution.control
    old_approval_id = po.approval_id
    assert control.get_approval(old_approval_id).state is ApprovalState.APPROVED

    def writer(form):
        base_order = order_service.get(po.po_id, identity=PLANNER)
        return erp.write_order(base_order, form)

    if entry == "control_execute_old":
        with pytest.raises(OrderStateError):
            control.execute(old_approval_id, PLANNER, erp_writer=writer)
    else:
        with pytest.raises(ApprovalStateError):
            order_service.execute_approved(po.po_id, PLANNER, erp_writer=writer)
    assert erp.orders_for_key("K1") == ()
    assert control.get_approval(old_approval_id).state is ApprovalState.APPROVED
    assert order_service.get_by_approval(old_approval_id, identity=PLANNER) == modified
    assert order_service.get_by_approval(modified.approval_id, identity=PLANNER) == modified
    assert order_service.get_by_key("K1", identity=PLANNER) == modified
    assert order_service.erp_writes == 0
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL


@pytest.mark.parametrize("entry", ["control_execute", "execute_approved"])
def test_failed_po_cannot_be_rewritten_via_direct_t308_entries_gap(entry):
    """修复前缺口 C：failed 单经两个受控入口可再次写入并置基础 PO confirmed。"""
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    erp.fail_next(FAULT_REJECT, key="K1", message="模拟 ERP 明确拒绝")
    rejected = execution.execute(po.po_id, PLANNER)
    assert rejected.status == "rejected"
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.FAILED
    control = execution.control
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.FAILED
    assert order_service.erp_writes == 0

    replay = execution.execute(po.po_id, PLANNER)
    assert replay is rejected
    assert erp.records == ()
    assert erp.write_calls == 1

    def writer(form):
        order_view = order_service.get(po.po_id, identity=PLANNER)
        return erp.write_order(order_view, form)

    with pytest.raises(OrderStateError):
        if entry == "control_execute":
            control.execute(po.approval_id, PLANNER, erp_writer=writer)
        else:
            order_service.execute_approved(po.po_id, PLANNER, erp_writer=writer)
    assert erp.orders_for_key("K1") == ()
    assert erp.write_calls == 1
    assert order_service.erp_writes == 0
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert order_service.get(po.po_id, identity=PLANNER) == base
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.FAILED
    assert view.erp_receipt is rejected
    erp_rows = [
        row
        for row in control.records_for("K1")
        if row.action_type == "erp_write"
    ]
    assert [row.outcome for row in erp_rows] == [
        LedgerOutcome.REJECTED.value,
        LedgerOutcome.DUPLICATE.value,
    ]


@pytest.mark.parametrize("bad_qty", [0, -1])
def test_service_execute_precheck_rejects_non_positive_quantity(
    monkeypatch, bad_qty
):
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    control = execution.control
    original_get = order_service.get

    def invalid_get(po_id, *, identity):
        found = original_get(po_id, identity=identity)
        if found is not None and found.po_id == po.po_id:
            return replace(found, qty=bad_qty, total=Decimal("0"))
        return found

    monkeypatch.setattr(order_service, "get", invalid_get)
    before_records = control.records
    before_calls = erp.write_calls

    with pytest.raises(OrderStateError) as exc_info:
        execution.execute(po.po_id, PLANNER)

    assert "数量" in str(exc_info.value)
    assert erp.write_calls == before_calls
    assert erp.records == ()
    assert order_service.erp_writes == 0
    assert control.records == before_records
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED


@pytest.mark.parametrize("fail", [False, True])
def test_reapproved_concurrent_replay_has_one_current_receipt(fail):
    orders, execution, erp = build_stack()
    _, po = make_approved_single_po(orders, execution, key="K1")
    modified = execution.modify_po(po.po_id, PLANNER, quantity=300)
    execution.submit(po.po_id, PLANNER)
    execution.approve(po.po_id, PM_ALICE)
    if fail:
        erp.fail_next(FAULT_REJECT, key="K1", message="拒绝")
    barrier = Barrier(6, timeout=5)

    def run(i):
        barrier.wait()
        if i == 5:
            with pytest.raises(OrderStateError):
                orders.control.execute(po.approval_id, PLANNER, erp_writer=lambda _: pytest.fail())
            return None
        return execution.execute(po.po_id, PLANNER)

    with ThreadPoolExecutor(max_workers=6) as pool:
        receipts = list(pool.map(run, range(6)))[:5]
    current = orders.get_by_approval(po.approval_id, identity=PLANNER)
    assert current == execution.get_by_approval(modified.approval_id, identity=PLANNER)
    assert current.status is (PoStatus.FAILED if fail else PoStatus.CONFIRMED)
    assert all(r is current.erp_receipt for r in receipts)
    assert not current.intent_released and not current.erp_in_flight
    assert erp.write_calls == 1
    assert len(erp.records) == orders.erp_writes == int(not fail)
    if not fail:
        assert erp.records[0].qty == 300
    rows = [r for r in orders.control.records_for("K1") if r.action_type == "erp_write"]
    assert len(rows) == 5 and all(r.approval_id == modified.approval_id for r in rows)
    assert sum(r.outcome == LedgerOutcome.DUPLICATE.value for r in rows) == 4



def test_manual_claim_is_not_unknown_and_unknown_cannot_be_cleared_by_hand():
    orders, execution, erp = build_stack()
    _, po = make_approved_single_po(orders, execution, key="K1")
    orders.claim_erp_write(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        execution.reconcile(po.po_id, PLANNER)
    orders.complete_erp_write(po.po_id, PLANNER)
    erp.fail_next(FAULT_UNKNOWN_AFTER_COMMIT, key="K1", message="超时")
    with pytest.raises(ErpReceiptUnknown):
        execution.execute(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        orders.complete_erp_write(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        orders.cancel_po(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        orders.execute_approved(po.po_id, PLANNER, erp_writer=lambda _: pytest.fail())
    assert execution.reconcile(po.po_id, PLANNER).status == "confirmed"
    assert erp.write_calls == 1
