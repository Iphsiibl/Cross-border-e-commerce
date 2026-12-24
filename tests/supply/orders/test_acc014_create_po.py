"""ACC-014：以已通过幂等校验的草稿创建待批采购单并记账。

依据：specs/assets/FR-027.yaml、specs/assets/FR-036.yaml、
S-001 §8.2.9 FR-027、§7.2.3、§10.1、§14.1.2、§17 ACC-014、
Q-014、Q-022、Q-037、Q-039、Q-074、Q-081、ADR-0002、ADR-0004。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from access.scope import MissingErpMapping, PermissionDenied, ErpAuthorization
from supply.approval import ApprovalError, ApprovalState, LedgerActionType
from supply.dedup import SubmitStatus
from supply.orders import (
    OrderInputError,
    OrderService,
    PoCreationError,
    PoStatus,
    PurchaseOrder,
)
from supply.policy import ApprovalNode, RiskLevel

from order_support import (
    BUYER,
    OUTSIDER,
    PLANNER,
    PLANNER_TWO,
    PM_ALICE,
    QTY,
    SCOPE,
    SKU,
    SUPPLIER_B,
    SimulatedErp,
    UNMAPPED,
    VIEWER,
    make_control,
    make_registry,
    standard_pool,
    stepping_clock,
)

OBSERVATION = date(2026, 9, 20)


def make_service(*, registry=None, clock=None):
    registry = registry if registry is not None else make_registry()
    service = OrderService(
        erp_registry=registry, clock=clock or stepping_clock()
    )
    return service, service.control


def submit_draft(service: OrderService, *, key: str = "K1", qty: int = QTY):
    result = service.submit_draft(
        PLANNER,
        idempotency_key=key,
        quantity=qty,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result.status is SubmitStatus.CREATED
    assert result.draft is not None
    return result.draft


def create_po(service: OrderService, draft, **overrides):
    kwargs = {
        "supplier_id": SUPPLIER_B,
        "unit_price": Decimal("20"),
        "draft_supplier_id": SUPPLIER_B,
    }
    kwargs.update(overrides)
    return service.create_po(draft, PLANNER, **kwargs)


# ---------------------------------------------------------------------------
# ACC-014 主断言
# ---------------------------------------------------------------------------


def test_acc014_create_po_from_validated_draft_returns_pending_po_and_one_ledger_record():
    """草稿 SKU、SUP-B、数量 240、单价 20 CNY、键 K1 创建 PO。"""
    service, control = make_service()
    draft = submit_draft(service)

    po = create_po(service, draft)

    assert isinstance(po, PurchaseOrder)
    assert isinstance(po.po_id, str) and po.po_id.strip()
    assert po.po_id.startswith("PO-2026-")
    assert po.draft_id == draft.draft_id
    assert po.sku_key == SKU
    assert po.supplier_id == SUPPLIER_B
    assert po.qty == 240
    assert po.unit_price == Decimal("20")
    assert po.total == Decimal("4800")
    assert po.idempotency_key == "K1"
    assert po.status is PoStatus.PENDING_APPROVAL
    assert po.status == "pending_approval"
    assert po.reversibility is False
    assert po.scope == SCOPE
    assert po.observation_date == OBSERVATION
    assert isinstance(po.approval_id, str) and po.approval_id.strip()

    approval = control.get_approval(po.approval_id)
    assert approval.state is ApprovalState.DRAFT
    assert approval.object_ref == po.po_id
    assert approval.scope == SCOPE
    assert approval.idempotency_key == "K1"
    assert approval.risk_level is RiskLevel.LOW
    assert approval.required_approvers == ("purchase_manager",)
    assert approval.policy_version == "supply_route_v1.0"
    assert "采购经理" in po.required_approver_labels

    records = control.records
    assert len(records) == 1
    record = records[0]
    assert record.action_type == LedgerActionType.PO_CREATE.value == "po_create"
    assert record.object_ref == po.po_id
    assert record.outcome == "success"
    assert record.risk_level is RiskLevel.LOW
    assert record.approval_id == po.approval_id
    assert record.idempotency_key == "K1"
    assert record.policy_version == "supply_route_v1.0"
    assert record.created_at.tzinfo is not None
    assert service.count(identity=PLANNER) == 1


def test_acc014_duplicate_same_key_returns_same_po_and_total_count_is_one():
    """同键重复创建返回同一 po_id，PO 总数为 1，账本不重复追加。"""
    service, control = make_service()
    draft = submit_draft(service)
    first = create_po(service, draft)
    records_before = control.records

    second = create_po(service, draft)
    third = create_po(
        service,
        draft,
        unit_price="20.00",
        supplier_id=SUPPLIER_B,
        draft_supplier_id=SUPPLIER_B,
    )

    assert second.po_id == first.po_id == third.po_id
    assert second.approval_id == first.approval_id
    assert service.count(identity=PLANNER) == 1
    assert control.records == records_before
    assert len(control.records) == 1


def test_acc014_replay_without_draft_supplier_returns_existing_po():
    """同键已存在采购单时优先返回原 PO，不因缺少 draft_supplier_id 报错。"""
    service, control = make_service()
    draft = submit_draft(service)
    first = create_po(service, draft)
    records_before = control.records

    for missing in ({}, {"draft_supplier_id": None}, {"draft_supplier_id": "   "}):
        replay = service.create_po(
            draft,
            PLANNER,
            supplier_id=SUPPLIER_B,
            unit_price=Decimal("20"),
            **missing,
        )
        assert replay.po_id == first.po_id
        assert replay == first

    assert service.count(identity=PLANNER) == 1
    assert control.records == records_before


@pytest.mark.parametrize(
    "change",
    [
        {"supplier_id": "SUP-X", "draft_supplier_id": "SUP-X"},
        {"unit_price": Decimal("21")},
        {"quantity": 230, "review": None},
    ],
)
def test_acc014_same_key_different_details_rejected_as_idempotency_conflict(change):
    """同键不同供应商、单价或数量不得返回已有 PO 或新建 PO。"""
    service, control = make_service()
    draft = submit_draft(service)
    first = create_po(service, draft)

    with pytest.raises(PoCreationError) as exc_info:
        create_po(service, draft, **change)

    message = str(exc_info.value)
    assert "幂等" in message or "不一致" in message
    assert service.count(identity=PLANNER) == 1
    assert service.get(first.po_id, identity=PLANNER) == first
    assert len(control.records) == 1


# ---------------------------------------------------------------------------
# 正常路径补充：高金额多审、显式审批人池策略判定
# ---------------------------------------------------------------------------


def test_high_value_po_gets_multi_approval_chain_and_stays_pending():
    """货值 500001 CNY 为 high 风险，多审链为采购经理、财务、负责人串行。"""
    service, control = make_service()
    result = service.submit_draft(
        PLANNER,
        idempotency_key="K-HIGH",
        quantity=1,
        sku="SKU-HIGH",
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    po = service.create_po(
        result.draft,
        PLANNER,
        supplier_id=SUPPLIER_B,
        unit_price=Decimal("500001"),
        draft_supplier_id=SUPPLIER_B,
    )

    assert po.total == Decimal("500001")
    assert po.status is PoStatus.PENDING_APPROVAL
    assert po.risk_level is RiskLevel.HIGH
    assert po.required_approvers == (
        ApprovalNode.PURCHASE_MANAGER.value,
        ApprovalNode.FINANCE_REVIEW.value,
        ApprovalNode.OWNER.value,
    )
    assert po.required_approver_labels == ("采购经理", "财务", "负责人")
    approval = control.get_approval(po.approval_id)
    assert approval.risk_level is RiskLevel.HIGH
    assert approval.required_nodes == (
        ApprovalNode.PURCHASE_MANAGER,
        ApprovalNode.FINANCE_REVIEW,
        ApprovalNode.OWNER,
    )
    assert len(control.records) == 1


def test_standard_approver_pool_passes_policy_decision_and_keeps_pending():
    service, control = make_service()
    draft = submit_draft(service)

    po = create_po(service, draft, approvers=standard_pool())

    assert po.status is PoStatus.PENDING_APPROVAL
    assert po.required_approvers == ("purchase_manager",)
    assert len(control.records) == 1


def test_policy_denies_when_approver_chain_cannot_be_formed():
    """Q-056：组不成合规审批链时策略拒绝，不发起审批、不建单。"""
    service, control = make_service()
    draft = submit_draft(service)

    with pytest.raises(PoCreationError) as exc_info:
        create_po(service, draft, approvers=[PLANNER])

    assert "策略" in str(exc_info.value) or "审批" in str(exc_info.value)
    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


# ---------------------------------------------------------------------------
# 输入与草稿校验：非法输入不产生任何业务写入
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("supplier", ["", "   ", None, 123])
def test_invalid_supplier_rejected_without_writes(supplier):
    service, control = make_service()
    draft = submit_draft(service)

    with pytest.raises(OrderInputError):
        create_po(service, draft, supplier_id=supplier)

    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


@pytest.mark.parametrize(
    "price",
    [None, "abc", Decimal("-0.01"), Decimal("NaN"), Decimal("Infinity"), 20.0, True],
)
def test_invalid_unit_price_rejected_without_writes(price):
    service, control = make_service()
    draft = submit_draft(service)

    with pytest.raises((OrderInputError, TypeError)):
        create_po(service, draft, unit_price=price)

    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


@pytest.mark.parametrize("quantity", [0, -1, 1.5, True, "240"])
def test_invalid_quantity_override_rejected_without_writes(quantity):
    service, control = make_service()
    draft = submit_draft(service)

    with pytest.raises(OrderInputError):
        create_po(service, draft, quantity=quantity)

    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


def test_bare_int_unit_price_uses_supply_main_unit_q107():
    """Q-107：供应链裸 int 金额按主单位，20 即 20 CNY。"""
    service, control = make_service()
    draft = submit_draft(service)

    po = create_po(service, draft, unit_price=20)

    assert po.total == Decimal("4800")
    assert po.unit_price == Decimal("20")
    assert len(control.records) == 1


def test_forged_or_missing_draft_is_rejected_without_writes():
    service, control = make_service()
    from supply.dedup import Draft

    forged = Draft(
        draft_id="D999",
        idempotency_key="K-FORGED",
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
        quantity=QTY,
    )
    with pytest.raises(PoCreationError) as exc_info:
        create_po(service, forged)
    assert "草稿" in str(exc_info.value)
    assert service.count(identity=PLANNER) == 0
    assert control.records == ()

    with pytest.raises(OrderInputError):
        service.create_po(
            object(), PLANNER, supplier_id=SUPPLIER_B, unit_price=Decimal("20")
        )
    assert control.records == ()


# ---------------------------------------------------------------------------
# 权限与店仓范围（FR-036、Q-074）
# ---------------------------------------------------------------------------


def test_viewer_cannot_create_po_and_no_writes():
    service, control = make_service()
    draft = submit_draft(service)
    before_drafts = service.drafts.count(identity=PLANNER)

    with pytest.raises(PermissionDenied):
        service.create_po(
            draft, VIEWER, supplier_id=SUPPLIER_B, unit_price=Decimal("20")
        )

    assert service.count(identity=PLANNER) == 0
    assert service.drafts.count(identity=PLANNER) == before_drafts
    assert control.records == ()
    assert service.erp_writes == 0


def test_buyer_can_create_po_per_run_capability():
    service, control = make_service()
    draft = submit_draft(service)

    po = service.create_po(
        draft,
        BUYER,
        supplier_id=SUPPLIER_B,
        unit_price=Decimal("20"),
        draft_supplier_id=SUPPLIER_B,
    )

    assert po.status is PoStatus.PENDING_APPROVAL
    assert len(control.records) == 1
    assert service.erp_writes == 0


def test_cross_store_actor_denied_without_writes():
    service, control = make_service()
    draft = submit_draft(service)

    with pytest.raises(PermissionDenied):
        service.create_po(
            draft, OUTSIDER, supplier_id=SUPPLIER_B, unit_price=Decimal("20")
        )

    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


def test_missing_erp_mapping_stops_without_writes():
    service, control = make_service()
    draft = submit_draft(service)

    with pytest.raises(MissingErpMapping):
        service.create_po(
            draft, UNMAPPED, supplier_id=SUPPLIER_B, unit_price=Decimal("20")
        )

    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


def test_erp_store_scope_must_cover_draft_scope():
    """Agent 与 ERP 授权交集缺少草稿店仓时拒绝且无写入。"""
    registry = make_registry(
        extra={
            BUYER.identity_id: ErpAuthorization(
                {("STORE-A", "W-OTHER")}, {"erp_write"}
            )
        }
    )
    service, control = make_service(registry=registry)
    draft = submit_draft(service)

    with pytest.raises(PermissionDenied):
        service.create_po(
            draft, BUYER, supplier_id=SUPPLIER_B, unit_price=Decimal("20")
        )

    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


def test_read_queries_respect_store_scope_and_read_permission():
    service, control = make_service()
    draft = submit_draft(service)
    po = create_po(service, draft)

    assert service.count(identity=PLANNER) == 1
    assert service.count(identity=VIEWER) == 1
    assert service.count(identity=OUTSIDER) == 0
    assert service.get(po.po_id, identity=PLANNER) == po
    assert service.get(po.po_id, identity=OUTSIDER) is None
    assert service.get_by_key("K1", identity=PLANNER) == po
    assert service.get_by_key("K1", identity=OUTSIDER) is None
    assert service.get_by_approval(po.approval_id, identity=PLANNER) == po
    assert service.get_by_approval(po.approval_id, identity=OUTSIDER) is None
    assert service.orders_for(PLANNER) == (po,)
    assert service.orders_for(OUTSIDER) == ()


# ---------------------------------------------------------------------------
# Q-074：审批单携带 PO 店仓范围，控制面绑定受控 ERP 授权表
# ---------------------------------------------------------------------------


def test_q074_approval_carries_po_scope_and_control_binds_erp_registry():
    service, control = make_service()
    draft = submit_draft(service)
    po = create_po(service, draft)
    approval = control.get_approval(po.approval_id)
    assert approval.scope == draft.scope == SCOPE

    # 非发起人不能提交；跨店仓审批人不属于自己的范围被拒绝。
    with pytest.raises(PermissionDenied):
        control.submit(po.approval_id, PLANNER_TWO)
    assert control.get_approval(po.approval_id).state is ApprovalState.DRAFT

    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)
    erp = SimulatedErp()
    executed = control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    assert executed.state is ApprovalState.EXECUTED
    assert len(erp.writes) == 1
    assert erp.writes[0].approval_id == po.approval_id
    assert erp.writes[0].scope == SCOPE
    # 写入成功后采购单进入 confirmed 并记录回执。
    confirmed = service.get(po.po_id, identity=PLANNER)
    assert confirmed.status is PoStatus.CONFIRMED
    assert confirmed.erp_receipt is not None
    assert getattr(confirmed.erp_receipt, "status", None) == "confirmed"
    assert [r.action_type for r in control.records] == [
        "po_create",
        "approval_submit",
        "approval_approve",
        "erp_write",
    ]
    # 可观测写入计数随实际模拟写入递增；重复执行被拒绝且计数不变。
    assert service.erp_writes == 1
    from supply.approval import ApprovalStateError

    with pytest.raises(ApprovalStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    assert len(erp.writes) == 1
    assert service.erp_writes == 1


def test_q074_execution_without_erp_write_interface_denied_no_write():
    registry = make_registry(
        extra={
            PLANNER_TWO.identity_id: ErpAuthorization({SCOPE}, set()),
        }
    )
    service, control = make_service(registry=registry)
    draft = submit_draft(service)
    po = create_po(service, draft)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)
    erp = SimulatedErp()
    before = control.records

    with pytest.raises(PermissionDenied):
        control.execute(po.approval_id, PLANNER_TWO, erp_writer=erp.write)

    assert erp.writes == []
    assert service.erp_writes == 0
    assert control.records == before
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED


def test_create_po_rejects_unknown_draft_without_approval_leak():
    service, control = make_service()
    from supply.dedup import Draft

    unknown = Draft(
        draft_id="D-UNKNOWN",
        idempotency_key="K-UNKNOWN",
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
        quantity=QTY,
    )
    with pytest.raises(PoCreationError):
        service.create_po(
            unknown,
            PLANNER,
            supplier_id=SUPPLIER_B,
            unit_price=Decimal("20"),
        )
    assert control.records == ()
    assert service.count(identity=PLANNER) == 0
    with pytest.raises(ApprovalError):
        control.get_approval("A-UNKNOWN")
