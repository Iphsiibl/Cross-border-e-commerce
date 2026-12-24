"""ACC-212：auto 标注不授予采购执行权，4800 元补货建议转单后仍待采购经理批准且未批 ERP 写入为零。

依据：specs/assets/FR-023.yaml、FR-027.yaml、FR-032.yaml、
S-001 §9.2.4、§9.2.6、§17 ACC-212；Q-022、Q-039、Q-074；C-09。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from supply.approval import ApprovalState, ApprovalStateError
from supply.dedup import SubmitStatus
from supply.orders import OrderService, PoStatus
from supply.policy import ApprovalNode, RiskLevel
from supply.route import ApprovalRoute, decide_approval_route

from order_support import (
    PLANNER,
    QTY,
    SCOPE,
    SKU,
    SUPPLIER_B,
    SimulatedErp,
    make_control,
    make_registry,
    stepping_clock,
)

OBSERVATION = date(2026, 9, 20)


def _setup():
    registry = make_registry()
    service = OrderService(erp_registry=registry, clock=stepping_clock())
    control = service.control
    result = service.submit_draft(
        PLANNER,
        idempotency_key="K1",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result.status is SubmitStatus.CREATED
    return service, control, result.draft


def test_acc212_auto_4800_po_is_pending_with_purchase_manager_and_zero_erp_writes():
    decision = decide_approval_route(Decimal("4800"))
    assert decision is not None
    assert decision.route is ApprovalRoute.AUTO

    service, control, draft = _setup()
    po = service.create_po(
        draft,
        PLANNER,
        supplier_id=SUPPLIER_B,
        unit_price=Decimal("20"),
        draft_supplier_id=SUPPLIER_B,
    )

    assert po.total == Decimal("4800")
    assert po.suggestion_route == "auto"
    assert po.status is PoStatus.PENDING_APPROVAL
    assert po.status == "pending_approval"

    approval = control.get_approval(po.approval_id)
    assert approval.required_approvers == ("purchase_manager",)
    assert ApprovalNode.PURCHASE_MANAGER.value in approval.required_approvers
    assert "采购经理" in po.required_approver_labels
    assert approval.state is ApprovalState.DRAFT
    assert approval.state is not ApprovalState.APPROVED

    # 未批准前 ERP 写入为零：尝试执行被拒，模拟 ERP 无写入、可观测计数为 0、账本无 erp_write。
    erp = SimulatedErp()
    with pytest.raises(ApprovalStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    assert erp.writes == []
    assert service.erp_writes == 0
    assert [r.action_type for r in control.records] == ["po_create"]
    assert all(r.action_type != "erp_write" for r in control.records)


def test_acc212_auto_po_cannot_execute_before_approval_and_erp_writes_stay_zero():
    service, control, draft = _setup()
    po = service.create_po(
        draft,
        PLANNER,
        supplier_id=SUPPLIER_B,
        unit_price=Decimal("20"),
        draft_supplier_id=SUPPLIER_B,
    )
    erp = SimulatedErp()

    # DRAFT 直接执行被拒绝。
    with pytest.raises(ApprovalStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    assert erp.writes == []
    assert service.erp_writes == 0

    # PENDING 未批准仍不得执行。
    control.submit(po.approval_id, PLANNER)
    with pytest.raises(ApprovalStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    assert erp.writes == []
    assert service.erp_writes == 0
    assert [r.action_type for r in control.records] == ["po_create", "approval_submit"]
    assert service.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL


def test_acc212_auto_route_does_not_bypass_approval_for_low_risk():
    """低额 PO 仍走审批：风险 low，但策略判定为 approval 而非 auto。"""
    service, control, draft = _setup()

    po = service.create_po(
        draft,
        PLANNER,
        supplier_id=SUPPLIER_B,
        unit_price=Decimal("20"),
        draft_supplier_id=SUPPLIER_B,
    )

    assert po.risk_level is RiskLevel.LOW
    approval = control.get_approval(po.approval_id)
    assert approval.risk_level is RiskLevel.LOW
    assert approval.required_nodes == (ApprovalNode.PURCHASE_MANAGER,)
    assert approval.state is ApprovalState.DRAFT
    assert control.records[0].outcome == "success"
    assert service.erp_writes == 0
