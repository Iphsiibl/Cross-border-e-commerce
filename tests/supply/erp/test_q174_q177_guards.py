"""Q-174 / Q-177：取消后禁止执行、在途不释放、重复绑定拒绝与接入约束。

依据：Q-174、Q-177、Q-053、ADR-0004、FR-028、FR-029、FR-033、
S-001 §8.2.10、§8.2.11、§12.1。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from supply.approval import ApprovalState, ControlPlane
from supply.dedup import SubmitStatus
from supply.orders import OrderInputError, OrderService, OrderStateError, PoStatus

import supply.erp as erp_module
from erp_support import (
    OBSERVATION,
    PLANNER,
    PM_ALICE,
    QTY,
    SCOPE,
    SKU,
    build_stack,
    make_approved_single_po,
    stepping_clock,
)


def _noop_hook(*args, **kwargs):
    return None


def test_q174_cancel_blocks_execute_keeps_approval_and_new_key_releases():
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")
    control = execution.control

    cancelled = execution.cancel(po.po_id, PLANNER, reason="计划变更")

    assert cancelled.status is PoStatus.CANCELLED
    assert cancelled.status_reason == "计划变更"
    view = execution.get(po.po_id, identity=PLANNER)
    assert view.status is PoStatus.CANCELLED
    assert view.intent_released is True
    # Q-174：取消只终止 PO，不自动驳回审批单。
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    cancel_rows = [
        row for row in control.records if row.action_type == "po_cancel"
    ]
    assert len(cancel_rows) == 1
    assert cancel_rows[0].outcome == "cancelled"
    assert cancel_rows[0].object_ref == po.po_id
    assert cancel_rows[0].approval_id == po.approval_id
    assert cancel_rows[0].idempotency_key == "K1"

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

    assert erp.records == ()
    assert order_service.erp_writes == 0
    assert control.records == before
    assert all(row.action_type != "erp_write" for row in control.records)
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert execution.get(po.po_id, identity=PLANNER).status is PoStatus.CANCELLED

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


def test_q174_in_flight_write_blocks_release_until_completed():
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")
    control = execution.control

    claimed = order_service.claim_erp_write(po.po_id, PLANNER)
    assert claimed.erp_in_flight is True

    cancelled = execution.cancel(po.po_id, PLANNER)

    assert cancelled.status is PoStatus.CANCELLED
    assert order_service.get(po.po_id, identity=PLANNER).erp_in_flight is True
    assert execution.get(po.po_id, identity=PLANNER).intent_released is False

    before = control.records
    with pytest.raises(OrderStateError):
        execution.execute(po.po_id, PLANNER)
    assert erp.records == ()
    assert control.records == before

    release_attempt = order_service.release_intent(po.po_id, PLANNER)
    assert release_attempt.released is False
    assert "在途" in release_attempt.message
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

    completed = order_service.complete_erp_write(po.po_id, PLANNER)
    assert completed.erp_in_flight is False
    release = order_service.release_intent(po.po_id, PLANNER)
    assert release.released is True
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

    before_execute = control.records
    with pytest.raises(OrderStateError):
        execution.execute(po.po_id, PLANNER)
    assert erp.records == ()
    assert control.records == before_execute
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED


def test_q174_cancel_after_modification_blocks_execute_even_after_endorsement():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    control = execution.control

    modified = execution.modify_po(po.po_id, PLANNER, quantity=300)
    new_approval_id = modified.approval_id

    cancelled = execution.cancel(po.po_id, PLANNER)

    assert cancelled.status is PoStatus.CANCELLED
    assert control.get_approval(new_approval_id).state is ApprovalState.DRAFT
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED

    before = control.records
    with pytest.raises(OrderStateError):
        execution.execute(po.po_id, PLANNER)
    assert erp.records == ()
    assert control.records == before

    execution.submit(po.po_id, PLANNER)
    execution.approve(po.po_id, PM_ALICE)
    assert control.get_approval(new_approval_id).state is ApprovalState.APPROVED
    before_execute = control.records
    with pytest.raises(OrderStateError):
        execution.execute(po.po_id, PLANNER)
    assert erp.records == ()
    assert control.records == before_execute


def test_q177_duplicate_binding_takeover_and_plain_control_are_rejected():
    order_service, execution, erp = build_stack()
    _, po = make_approved_single_po(order_service, execution, key="K1")
    control = execution.control
    registry = order_service.erp_registry

    with pytest.raises(OrderInputError) as exc_info:
        control.bind_erp_write_hooks(guard=_noop_hook, observer=_noop_hook)
    message = str(exc_info.value)
    assert "已绑定" in message or "重复" in message or "接管" in message

    with pytest.raises(OrderInputError) as exc_info:
        OrderService(
            erp_registry=registry, control=control, clock=stepping_clock()
        )
    message = str(exc_info.value)
    assert "已绑定" in message or "重复" in message or "接管" in message

    with pytest.raises(OrderInputError) as exc_info:
        OrderService(
            erp_registry=registry,
            control=ControlPlane(
                erp_registry=registry, clock=stepping_clock()
            ),
            clock=stepping_clock(),
        )
    assert "守卫" in str(exc_info.value) or "控制面" in str(exc_info.value)

    with pytest.raises(OrderInputError) as exc_info:
        order_service.drafts.bind_release_guard(_noop_hook)
    message = str(exc_info.value)
    assert "已绑定" in message or "重复" in message or "接管" in message

    cancelled = execution.cancel(po.po_id, PLANNER)
    assert cancelled.status is PoStatus.CANCELLED
    with pytest.raises(OrderStateError):
        execution.execute(po.po_id, PLANNER)
    with pytest.raises(OrderStateError):
        control.execute(
            po.approval_id, PLANNER, erp_writer=lambda form: "PO-2026-0001"
        )
    assert erp.records == ()
    assert order_service.erp_writes == 0
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED


def test_q177_module_uses_only_guarded_entries_and_no_private_attribute_access():
    root = Path(__file__).resolve().parents[3] / "src" / "supply" / "erp"
    files = sorted(root.glob("*.py"))
    assert files, "src/supply/erp 应包含实现文件"

    sources = {path.name: path.read_text(encoding="utf-8") for path in files}

    uses_execute_approved = False
    uses_guarded_control_execute = False
    for name, source in sources.items():
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr.startswith("_") and not node.attr.startswith("__"):
                # 仅允许访问本模块自身的 self._* 状态，禁止访问上游服务/控制面私有属性。
                assert isinstance(node.value, ast.Name) and node.value.id == "self", (
                    f"{name}: 禁止访问非自身私有属性 {ast.dump(node)}"
                )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "execute":
                    assert not (
                        isinstance(node.func.value, ast.Name)
                        and node.func.value.id == "ControlPlane"
                    ), f"{name}: 禁止直接调用未绑定的 ControlPlane.execute"
                if node.func.attr == "execute_approved":
                    uses_execute_approved = True
                if (
                    node.func.attr == "execute"
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr == "control"
                ):
                    uses_guarded_control_execute = True

    assert uses_execute_approved, "应通过 service.execute_approved 执行获批采购"
    assert uses_guarded_control_execute, "应通过 service.control.execute 执行修改后审批"

    docstring = erp_module.__doc__ or ""
    for needle in (
        "service.control.execute",
        "service.execute_approved",
        "ControlPlane.execute",
        "私有属性",
        "复核清单",
        "OrderInputError",
        "已知缺口",
        "order_service.reject_po",
    ):
        assert needle in docstring, f"模块说明缺少 Q-177 接入约束关键词：{needle}"
    assert len(erp_module.REVIEW_CHECKLIST) >= 5
    joined_checklist = "\n".join(erp_module.REVIEW_CHECKLIST)
    for needle in ("取消", "在途", "重复绑定", "唯一回执", "已执行", "已知缺口"):
        assert needle in joined_checklist
