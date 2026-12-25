"""上游守卫/状态同步缺口显式固定与已实现同步的回归测试。

依据：独立复核阻断 1（守卫绕过）与阻断 2（状态分叉），Q-026、Q-053、
Q-081、Q-174、Q-177、ACC-025、ACC-216。

本文件分两类：
1. 已用 T-308 公开接口实现的同步（修改后驳回经 ``order_service.reject_po``
   同步 rejected 并释放意图）；
2. 现有 T-308 公开接口无法补齐的缺口，逐条固定当前真实行为；T-308 授权
   修复后，相关测试应改为断言拦截/同步成功，不得用 xfail 或跳过掩盖。
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from supply.approval import ApprovalState, LedgerOutcome
from supply.dedup import SubmitStatus
from supply.erp import FAULT_REJECT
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


# ---------------------------------------------------------------------------
# 一、已实现同步：修改后驳回同步上游 rejected 并释放意图
# ---------------------------------------------------------------------------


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
    # 公开 reject_po 的副作用：同时驳回基础 PO 的原审批引用（历史审批）。
    assert control.get_approval(po.approval_id).state is ApprovalState.REJECTED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.REJECTED
    assert base.intent_released is True
    assert base.approval_id == po.approval_id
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
        "approval_reject",
    ]
    rejected_approvals = {
        row.approval_id for row in rows if row.action_type == "approval_reject"
    }
    assert rejected_approvals == {po.approval_id, new_approval_id}

    created = _submit_new_key(order_service, key="K2")
    assert created.status is SubmitStatus.CREATED
    assert created.draft.draft_id != draft.draft_id
    replay = _submit_new_key(order_service, key="K1")
    assert replay.status is SubmitStatus.EXISTING


def test_modified_reject_cross_chain_actor_cannot_sync_upstream_gap():
    """已知缺口 E：原审批链不含当前驳回节点时，基础状态仍 pending。"""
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
    assert rejected.intent_released is False
    assert control.get_approval(new_approval_id).state is ApprovalState.REJECTED
    # 原审批（低额单审）状态未变，公开 reject_po 因跨链授权失败未同步基础状态。
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.PENDING_APPROVAL
    assert base.intent_released is False
    blocked = _submit_new_key(order_service, key="K2")
    assert blocked.status is SubmitStatus.DUPLICATE_INTENT
    assert order_service.drafts.count(identity=PLANNER) == 1
    assert erp.records == ()


# ---------------------------------------------------------------------------
# 二、上游缺口显式固定（当前行为，修复后须改为断言拦截）
# ---------------------------------------------------------------------------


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


def test_modified_confirmed_upstream_cancel_succeeds_and_releases_intent_gap():
    """已知缺口 D：修改后成功写入，上游基础 PO 未同步 confirmed。"""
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

    # 基础状态仍为 pending_approval，erp_receipt 为空，erp_writes 为 0。
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.PENDING_APPROVAL
    assert base.erp_receipt is None
    assert order_service.erp_writes == 0
    assert base.qty == QTY
    assert base.approval_id == po.approval_id

    # 本服务入口拦截取消与释放回执。
    with pytest.raises(OrderStateError):
        execution.cancel(po.po_id, PLANNER)
    assert order_service.release_intent(po.po_id, PLANNER).released is False

    # 缺口 D：上游 cancel_po 仍可取消并释放意图，执行层视图仍为 confirmed。
    cancelled = order_service.cancel_po(po.po_id, PLANNER, reason="复核缺口 D")
    assert cancelled.status is PoStatus.CANCELLED
    assert cancelled.intent_released is True
    assert order_service.get(po.po_id, identity=PLANNER).status is PoStatus.CANCELLED
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED

    created = _submit_new_key(order_service, key="K2")
    assert created.status is SubmitStatus.CREATED
    assert created.draft.draft_id != draft.draft_id


def test_modified_confirmed_upstream_reject_po_releases_intent_gap():
    """已知缺口 D：修改后确认单经上游 reject_po 仍可释放意图并新建草稿。"""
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
        PoStatus.PENDING_APPROVAL
    )
    assert order_service.release_intent(po.po_id, PLANNER).released is False

    # 缺口 D：上游 reject_po 驳回基础历史旧审批并释放意图。
    rejected_base = order_service.reject_po(po.po_id, PM_ALICE)

    assert rejected_base.status is PoStatus.REJECTED
    assert rejected_base.intent_released is True
    assert control.get_approval(po.approval_id).state is ApprovalState.REJECTED
    assert control.get_approval(new_approval_id).state is ApprovalState.EXECUTED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.REJECTED
    assert base.intent_released is True
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.CONFIRMED
    assert view.erp_receipt == receipt
    assert len(erp.records) == 1

    created = _submit_new_key(order_service, key="K2")
    assert created.status is SubmitStatus.CREATED
    assert created.draft.draft_id != draft.draft_id


@pytest.mark.parametrize("upstream_action", ["cancel_po", "reject_po"])
def test_failed_po_upstream_release_intent_gap(upstream_action):
    """已知缺口 C：failed 单经上游 cancel_po/reject_po 可释放意图并新建草稿。"""
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")
    erp.fail_next(FAULT_REJECT, key="K1", message="模拟 ERP 明确拒绝")
    rejected = execution.execute(po.po_id, PLANNER)
    assert rejected.status == "rejected"
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.FAILED
    control = execution.control
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert order_service.get(po.po_id, identity=PLANNER).status is (
        PoStatus.PENDING_APPROVAL
    )
    assert order_service.release_intent(po.po_id, PLANNER).released is False
    assert erp.records == ()

    # 本服务入口按 failed 视图拦截取消/驳回。
    with pytest.raises(OrderStateError):
        execution.cancel(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        execution.reject(po.po_id, PM_ALICE)

    if upstream_action == "cancel_po":
        upstream = order_service.cancel_po(po.po_id, PLANNER, reason="复核缺口 C")
        expected_status = PoStatus.CANCELLED
    else:
        upstream = order_service.reject_po(po.po_id, PM_ALICE)
        expected_status = PoStatus.REJECTED

    assert upstream.status is expected_status
    assert upstream.intent_released is True
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is expected_status
    assert base.intent_released is True
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.FAILED
    assert view.erp_receipt is rejected
    assert view.intent_released is True
    assert erp.records == ()

    created = _submit_new_key(order_service, key="K2")
    assert created.status is SubmitStatus.CREATED
    assert created.draft.draft_id != draft.draft_id


def test_modified_cancelled_reapproved_new_approval_can_bypass_guard_gap():
    """已知缺口 A：修改后取消再批准的新审批经 control.execute 可写入。"""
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

    # 本服务入口与原审批守卫入口均拦截。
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

    # 缺口 A：新审批未映射到守卫，直接 control.execute 写入成功。
    control.execute(new_approval_id, PLANNER, erp_writer=writer)

    assert control.get_approval(new_approval_id).state is ApprovalState.EXECUTED
    records = erp.orders_for_key("K1")
    assert len(records) == 1
    assert records[0].qty == 300
    assert order_service.get(po.po_id, identity=PLANNER).status is PoStatus.CANCELLED
    assert order_service.erp_writes == 0
    erp_rows = [
        row
        for row in control.records_for("K1")
        if row.action_type == "erp_write"
    ]
    assert [row.outcome for row in erp_rows] == [LedgerOutcome.EXECUTED.value]


@pytest.mark.parametrize("entry", ["control_execute_old", "execute_approved"])
def test_modified_old_approval_reference_writes_old_quantity_gap(entry):
    """已知缺口 B：修改后用旧审批引用经两个受控入口按旧数量写入。"""
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    modified = execution.modify_po(po.po_id, PLANNER, quantity=300)
    assert modified.status is PoStatus.PENDING_APPROVAL
    assert modified.qty == 300
    control = execution.control
    old_approval_id = po.approval_id
    assert control.get_approval(old_approval_id).state is ApprovalState.APPROVED

    def writer(form):
        # 旧审批执行时基础订单仍为旧数量 240。
        base_order = order_service.get(po.po_id, identity=PLANNER)
        return erp.write_order(base_order, form)

    if entry == "control_execute_old":
        control.execute(old_approval_id, PLANNER, erp_writer=writer)
    else:
        order_service.execute_approved(po.po_id, PLANNER, erp_writer=writer)

    records = erp.orders_for_key("K1")
    assert len(records) == 1
    assert records[0].qty == QTY
    assert records[0].total == Decimal("4800")
    assert records[0].approval_id == old_approval_id
    assert control.get_approval(old_approval_id).state is ApprovalState.EXECUTED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.CONFIRMED
    assert order_service.erp_writes == 1
    # 执行层视图仍停在修改后的 pending_approval，与上游分叉。
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL


@pytest.mark.parametrize("entry", ["control_execute", "execute_approved"])
def test_failed_po_can_be_rewritten_via_direct_t308_entries_gap(entry):
    """已知缺口 C：failed 单经两个受控入口可再次写入并置基础 PO confirmed。"""
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    erp.fail_next(FAULT_REJECT, key="K1", message="模拟 ERP 明确拒绝")
    rejected = execution.execute(po.po_id, PLANNER)
    assert rejected.status == "rejected"
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.FAILED
    control = execution.control
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    base = order_service.get(po.po_id, identity=PLANNER)
    assert base.status is PoStatus.PENDING_APPROVAL
    assert order_service.erp_writes == 0

    # 本服务入口重复调用复用拒绝回执，不重新写入。
    replay = execution.execute(po.po_id, PLANNER)
    assert replay is rejected
    assert erp.records == ()
    assert erp.write_calls == 1

    def writer(form):
        order_view = order_service.get(po.po_id, identity=PLANNER)
        return erp.write_order(order_view, form)

    if entry == "control_execute":
        control.execute(po.approval_id, PLANNER, erp_writer=writer)
    else:
        order_service.execute_approved(po.po_id, PLANNER, erp_writer=writer)

    records = erp.orders_for_key("K1")
    assert len(records) == 1
    assert erp.write_calls == 2
    assert order_service.erp_writes == 1
    assert control.get_approval(po.approval_id).state is ApprovalState.EXECUTED
    assert order_service.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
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
        LedgerOutcome.EXECUTED.value,
    ]


# ---------------------------------------------------------------------------
# 三、数量 <= 0 服务层前置校验
# ---------------------------------------------------------------------------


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
