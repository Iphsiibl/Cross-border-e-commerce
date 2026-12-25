"""ACC-213：待批单边界、复核拒绝、并发唯一、意图占用释放与停止审计。

依据：specs/assets/FR-027.yaml、FR-023.yaml、FR-032.yaml、FR-033.yaml、
S-001 §8.2.9、§9.2.4、§17 ACC-213；Q-022、Q-037、Q-039、Q-053、Q-073、
Q-074、Q-080、Q-081；ADR-0001、ADR-0004。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from decimal import Decimal
from threading import Barrier

import pytest

from access.scope import PermissionDenied
from supply.approval import ApprovalState, ApprovalStateError, PolicyVersionError
from supply.dedup import Draft, SubmitStatus
from supply.orders import (
    OrderInputError,
    OrderService,
    OrderStateError,
    OrderStoppedError,
    PlannerReview,
    PoCreationError,
    PoStatus,
    StopAudit,
)
from supply.policy import ApprovalNode
from supply.replenish import ErpComparison, ErpComparisonStatus
from supply.route import ApprovalRoute, decide_approval_route
from supply.stops import (
    StopCheckInput,
    StopReason,
    StopResult,
    StopStatus,
    SupplierCandidate,
    detect_stops,
)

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
    SUPPLIER_C,
    VIEWER,
    SimulatedErp,
    make_control,
    make_registry,
    stepping_clock,
)

OBSERVATION = date(2026, 9, 20)


def make_service(registry=None, clock=None):
    registry = registry if registry is not None else make_registry()
    clock = clock or stepping_clock()
    service = OrderService(erp_registry=registry, clock=clock)
    return service, service.control


def submit_draft(service: OrderService, *, key: str = "K1", qty: int = QTY, sku: str = SKU):
    result = service.submit_draft(
        PLANNER,
        idempotency_key=key,
        quantity=qty,
        sku=sku,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result.status is SubmitStatus.CREATED, result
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


def run_concurrently(actions):
    barrier = Barrier(len(actions))
    results: list[object] = [None] * len(actions)
    errors: list[BaseException | None] = [None] * len(actions)

    def worker(index: int) -> None:
        barrier.wait()
        try:
            results[index] = actions[index]()
        except BaseException as exc:  # noqa: BLE001 - 测试记录所有异常供断言
            errors[index] = exc

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        list(pool.map(worker, range(len(actions))))
    return results, errors


# ---------------------------------------------------------------------------
# ACC-213 第一部分：4800 元 auto PO 仍待批、ERP 写入为零、reversibility=false
# ---------------------------------------------------------------------------


def test_acc213_4800_auto_po_pending_zero_erp_and_irreversible():
    assert decide_approval_route(Decimal("4800")).route is ApprovalRoute.AUTO
    service, control = make_service()
    draft = submit_draft(service)

    po = create_po(service, draft)

    assert po.status is PoStatus.PENDING_APPROVAL
    assert po.total == Decimal("4800")
    assert po.reversibility is False
    assert po.suggestion_route == "auto"
    assert service.erp_writes == 0
    assert [r.action_type for r in control.records] == ["po_create"]
    approval = control.get_approval(po.approval_id)
    assert approval.state is ApprovalState.DRAFT
    assert approval.required_approvers == (ApprovalNode.PURCHASE_MANAGER.value,)


# ---------------------------------------------------------------------------
# ACC-213 第二部分：供应商/数量与草稿不一致且未复核时拒绝；ERP 对照未复核阻断
# ---------------------------------------------------------------------------


def test_acc213_supplier_mismatch_without_review_rejected_with_readable_reason():
    service, control = make_service()
    draft = submit_draft(service)

    with pytest.raises(PoCreationError) as exc_info:
        create_po(
            service,
            draft,
            supplier_id=SUPPLIER_C,
            draft_supplier_id=SUPPLIER_B,
        )

    message = str(exc_info.value)
    assert "供应商" in message
    assert "复核" in message
    assert service.count(identity=PLANNER) == 0
    assert control.records == ()
    assert service.erp_writes == 0


def test_acc213_supplier_mismatch_with_planner_review_allowed_still_pending():
    service, control = make_service()
    draft = submit_draft(service)
    review = PlannerReview(
        reviewed_by=PLANNER_TWO,
        supplier_id=SUPPLIER_C,
        quantity=QTY,
    )

    po = create_po(
        service,
        draft,
        supplier_id=SUPPLIER_C,
        draft_supplier_id=SUPPLIER_B,
        review=review,
    )

    assert po.supplier_id == SUPPLIER_C
    assert po.status is PoStatus.PENDING_APPROVAL
    assert "purchase_manager" in po.required_approvers
    assert service.erp_writes == 0
    assert [r.action_type for r in control.records] == ["po_create"]
    assert control.get_approval(po.approval_id).state is ApprovalState.DRAFT


@pytest.mark.parametrize(
    "reviewer",
    [VIEWER, BUYER, OUTSIDER],
    ids=["viewer", "buyer-not-planner", "cross-store-planner"],
)
def test_acc213_supplier_mismatch_review_must_be_authorized_planner(reviewer):
    service, control = make_service()
    draft = submit_draft(service)
    review = PlannerReview(
        reviewed_by=reviewer,
        supplier_id=SUPPLIER_C,
        quantity=QTY,
    )

    with pytest.raises(PermissionDenied):
        create_po(
            service,
            draft,
            supplier_id=SUPPLIER_C,
            draft_supplier_id=SUPPLIER_B,
            review=review,
        )

    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


def test_acc213_review_must_match_requested_supplier_and_quantity():
    service, control = make_service()
    draft = submit_draft(service)

    wrong_supplier = PlannerReview(
        reviewed_by=PLANNER_TWO, supplier_id=SUPPLIER_B, quantity=QTY
    )
    with pytest.raises(PoCreationError) as exc_info:
        create_po(
            service,
            draft,
            supplier_id=SUPPLIER_C,
            draft_supplier_id=SUPPLIER_B,
            review=wrong_supplier,
        )
    assert "复核" in str(exc_info.value)

    wrong_qty = PlannerReview(
        reviewed_by=PLANNER_TWO, supplier_id=SUPPLIER_B, quantity=240
    )
    with pytest.raises(PoCreationError):
        create_po(service, draft, quantity=230, review=wrong_qty)

    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


def test_acc213_quantity_mismatch_without_review_rejected_with_readable_reason():
    service, control = make_service()
    draft = submit_draft(service)

    with pytest.raises(PoCreationError) as exc_info:
        create_po(service, draft, quantity=230)

    message = str(exc_info.value)
    assert "数量" in message
    assert "复核" in message
    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


def test_acc213_quantity_mismatch_with_planner_review_allowed():
    service, control = make_service()
    draft = submit_draft(service)
    review = PlannerReview(
        reviewed_by=PLANNER_TWO, supplier_id=SUPPLIER_B, quantity=230
    )

    po = create_po(service, draft, quantity=230, review=review)

    assert po.qty == 230
    assert po.total == Decimal("4600")
    assert po.status is PoStatus.PENDING_APPROVAL
    assert len(control.records) == 1


def _quantity_diff_comparison() -> ErpComparison:
    return ErpComparison(
        status=ErpComparisonStatus.QUANTITY_DIFF,
        label="数量差异",
        agent_qty=240,
        erp_qty=260,
        review_required=True,
        message="Agent 建议 240，ERP 建议 260，待计划员复核",
    )


def test_acc213_erp_comparison_requiring_review_blocks_transfer_without_review():
    service, control = make_service()
    draft = submit_draft(service)

    with pytest.raises(PoCreationError) as exc_info:
        create_po(service, draft, erp_comparison=_quantity_diff_comparison())

    message = str(exc_info.value)
    assert "ERP" in message
    assert "复核" in message
    assert service.count(identity=PLANNER) == 0
    assert control.records == ()


def test_acc213_erp_comparison_reviewed_by_planner_still_requires_approval():
    service, control = make_service()
    draft = submit_draft(service)
    review = PlannerReview(
        reviewed_by=PLANNER_TWO,
        supplier_id=SUPPLIER_B,
        quantity=QTY,
        erp_reviewed=True,
    )

    po = create_po(
        service, draft, erp_comparison=_quantity_diff_comparison(), review=review
    )

    assert po.status is PoStatus.PENDING_APPROVAL
    assert service.erp_writes == 0
    assert len(control.records) == 1


def test_consistent_erp_comparison_does_not_require_review():
    service, control = make_service()
    draft = submit_draft(service)
    comparison = ErpComparison(
        status=ErpComparisonStatus.CONSISTENT,
        label="一致",
        agent_qty=240,
        erp_qty=240,
        review_required=False,
        message="一致",
    )

    po = create_po(service, draft, erp_comparison=comparison)

    assert po.status is PoStatus.PENDING_APPROVAL
    assert len(control.records) == 1


# ---------------------------------------------------------------------------
# ACC-213 第三部分：并发以同键创建 5 次只产生 1 个 PO
# ---------------------------------------------------------------------------


def test_acc213_five_concurrent_same_key_creates_only_one_po():
    service, control = make_service()
    draft = submit_draft(service)

    actions = [lambda: create_po(service, draft) for _ in range(5)]
    results, errors = run_concurrently(actions)

    assert errors == [None] * 5
    po_ids = {po.po_id for po in results}
    approval_ids = {po.approval_id for po in results}
    assert len(po_ids) == 1
    assert len(approval_ids) == 1
    assert service.count(identity=PLANNER) == 1
    po_records = [r for r in control.records if r.action_type == "po_create"]
    assert len(po_records) == 1
    assert len(control.records) == 1
    assert service.erp_writes == 0


# ---------------------------------------------------------------------------
# ACC-213 第四部分：Q-053 转 PO 后继续占用意图、驳回/取消按条件释放、旧键不重建
# ---------------------------------------------------------------------------


def test_acc213_intent_stays_occupied_after_po_conversion():
    service, control = make_service()
    draft = submit_draft(service)
    po = create_po(service, draft)

    duplicate = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )

    assert duplicate.status is SubmitStatus.DUPLICATE_INTENT
    assert duplicate.draft == draft
    assert f"已有草稿 {draft.draft_id}" in duplicate.message
    replay = service.submit_draft(
        PLANNER,
        idempotency_key="K1",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert replay.status is SubmitStatus.EXISTING
    assert replay.draft == draft
    assert service.drafts.count(identity=PLANNER) == 1
    assert service.count(identity=PLANNER) == 1
    assert service.get_by_key("K1", identity=PLANNER) == po


def test_acc213_reject_releases_intent_and_concurrent_new_keys_create_one_draft():
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)
    control.submit(po.approval_id, PLANNER)

    rejected = service.reject_po(po.po_id, PM_ALICE)

    assert rejected.status is PoStatus.REJECTED
    assert control.get_approval(po.approval_id).state is ApprovalState.REJECTED
    draft_after_reject = service.drafts.count(identity=PLANNER)
    assert draft_after_reject == 1

    # 释放后以不同新键并发重提同一意图：只产生一份新草稿。
    keys = ["K2", "K3", "K4", "K5", "K6"]
    results, errors = run_concurrently(
        [
            lambda key=key: service.submit_draft(
                PLANNER,
                idempotency_key=key,
                quantity=QTY,
                sku=SKU,
                observation_date=OBSERVATION,
                scope=SCOPE,
            )
            for key in keys
        ]
    )
    assert errors == [None] * 5
    created = [r for r in results if r.status is SubmitStatus.CREATED]
    duplicates = [r for r in results if r.status is SubmitStatus.DUPLICATE_INTENT]
    assert len(created) == 1
    assert len(duplicates) == 4
    new_draft = created[0].draft
    assert new_draft.draft_id != draft.draft_id
    assert new_draft.quantity == QTY
    assert all(r.draft == new_draft for r in duplicates)
    assert service.drafts.count(identity=PLANNER) == 2

    # 旧键重放返回原草稿与已驳回的同一 PO，不重建草稿或 PO。
    old_replay = service.submit_draft(
        PLANNER,
        idempotency_key="K1",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert old_replay.status is SubmitStatus.EXISTING
    assert old_replay.draft == draft
    assert service.drafts.count(identity=PLANNER) == 2
    old_po = create_po(service, draft)
    assert old_po.po_id == po.po_id
    assert old_po.status is PoStatus.REJECTED
    assert service.count(identity=PLANNER) == 1

    new_po = create_po(service, new_draft, supplier_id=SUPPLIER_B, unit_price=Decimal("20"))
    assert new_po.po_id != po.po_id
    assert new_po.idempotency_key == new_draft.idempotency_key
    assert new_po.status is PoStatus.PENDING_APPROVAL
    assert service.count(identity=PLANNER) == 2


def test_acc213_release_blocked_when_another_active_po_exists():
    service, control = make_service()
    draft1 = submit_draft(service, key="K1")
    po1 = create_po(service, draft1)
    control.submit(po1.approval_id, PLANNER)
    service.reject_po(po1.po_id, PM_ALICE)

    result2 = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result2.status is SubmitStatus.CREATED
    po2 = create_po(service, result2.draft)
    assert po2.status is PoStatus.PENDING_APPROVAL

    release = service.release_intent(po1.po_id, PLANNER)

    assert release.released is False
    assert f"有效采购单 {po2.po_id}" in release.message
    assert "已释放" not in release.message
    occupied = service.submit_draft(
        PLANNER,
        idempotency_key="K7",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert occupied.status is SubmitStatus.DUPLICATE_INTENT
    assert occupied.draft == result2.draft

    # 驳回首张有效 PO 后才真正释放，新键可再建草稿。
    rejected2 = service.reject_po(po2.po_id, PM_ALICE)
    assert rejected2.status is PoStatus.REJECTED
    result3 = service.submit_draft(
        PLANNER,
        idempotency_key="K7",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result3.status is SubmitStatus.CREATED
    assert result3.draft.draft_id not in (draft1.draft_id, result2.draft.draft_id)


def test_acc213_release_blocked_branch_reports_active_po():
    """存在另一有效采购单时，释放调用必须真正走有效 PO 阻断分支并指明该单。"""
    service, control = make_service()
    draft1 = submit_draft(service, key="K1")
    po1 = create_po(service, draft1)
    service.cancel_po(po1.po_id, PLANNER)

    result2 = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result2.status is SubmitStatus.CREATED
    po2 = create_po(service, result2.draft)

    release = service.release_intent(po1.po_id, PLANNER)
    assert release.released is False
    assert f"有效采购单 {po2.po_id}" in release.message
    assert "在途" not in release.message
    assert "已释放" not in release.message

    occupied = service.submit_draft(
        PLANNER,
        idempotency_key="K3",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert occupied.status is SubmitStatus.DUPLICATE_INTENT
    active = [
        order
        for order in service.orders_for(PLANNER)
        if order.status is PoStatus.PENDING_APPROVAL
    ]
    assert active == [po2]


def test_acc213_release_blocked_while_erp_write_in_flight_then_releases():
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)
    claimed = service.claim_erp_write(po.po_id, PLANNER)
    assert claimed.erp_in_flight is True
    assert service.erp_writes == 0

    rejected = service.reject_po(po.po_id, PM_ALICE)
    assert rejected.status is PoStatus.REJECTED
    assert rejected.erp_in_flight is True

    blocked = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert blocked.status is SubmitStatus.DUPLICATE_INTENT
    assert service.drafts.count(identity=PLANNER) == 1

    release_attempt = service.release_intent(po.po_id, PLANNER)
    assert release_attempt.released is False
    assert "在途" in release_attempt.message

    completed = service.complete_erp_write(po.po_id, PLANNER)
    assert completed.erp_in_flight is False
    release = service.release_intent(po.po_id, PLANNER)
    assert release.released is True
    assert release.draft == draft

    created = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert created.status is SubmitStatus.CREATED
    assert created.draft.draft_id != draft.draft_id
    assert all(r.action_type != "erp_write" for r in control.records)


def test_acc213_cancel_releases_intent_and_respects_permissions():
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)

    with pytest.raises(PermissionDenied):
        service.cancel_po(po.po_id, VIEWER)
    with pytest.raises(PermissionDenied):
        service.cancel_po(po.po_id, OUTSIDER)
    assert service.get(po.po_id, identity=PLANNER).status is PoStatus.PENDING_APPROVAL

    cancelled = service.cancel_po(po.po_id, PLANNER, reason="需求取消")

    assert cancelled.status is PoStatus.CANCELLED
    assert cancelled.status_reason == "需求取消"
    assert cancelled.intent_released is True
    assert service.get(po.po_id, identity=PLANNER).status is PoStatus.CANCELLED
    cancel_records = [r for r in control.records if r.action_type == "po_cancel"]
    assert len(cancel_records) == 1
    assert cancel_records[0].outcome == "cancelled"
    assert cancel_records[0].object_ref == po.po_id
    assert cancel_records[0].approval_id == po.approval_id
    assert cancel_records[0].idempotency_key == "K1"
    assert cancel_records[0].policy_version == "supply_route_v1.0"
    with pytest.raises(OrderStateError):
        service.cancel_po(po.po_id, PLANNER)
    assert len([r for r in control.records if r.action_type == "po_cancel"]) == 1

    created = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert created.status is SubmitStatus.CREATED
    assert created.draft.draft_id != draft.draft_id


def test_acc213_cancel_with_in_flight_write_waits_before_release():
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)
    service.claim_erp_write(po.po_id, PLANNER)

    cancelled = service.cancel_po(po.po_id, PLANNER)
    assert cancelled.status is PoStatus.CANCELLED
    # 取消后即使审批已 APPROVED，执行 ERP 写入也被守卫拒绝且无写入。
    erp = SimulatedErp()
    with pytest.raises(OrderStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    with pytest.raises(OrderStateError):
        service.execute_approved(po.po_id, PLANNER, erp_writer=erp.write)
    assert erp.writes == []
    assert service.erp_writes == 0
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    blocked = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert blocked.status is SubmitStatus.DUPLICATE_INTENT

    service.complete_erp_write(po.po_id, PLANNER)
    release = service.release_intent(po.po_id, PLANNER)
    assert release.released is True
    created = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert created.status is SubmitStatus.CREATED


def test_acc213_release_intent_requires_run_and_scope():
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)
    service.cancel_po(po.po_id, PLANNER)
    # 已自动释放后再次显式调用仍需权限校验。
    with pytest.raises(PermissionDenied):
        service.release_intent(po.po_id, VIEWER)
    with pytest.raises(PermissionDenied):
        service.release_intent(po.po_id, OUTSIDER)


def test_acc213_stale_release_of_rejected_po_keeps_new_draft_occupied():
    """驳回自动释放后提交 D2，再对旧 PO1 调 release_intent 不得释放 D2 的意图。"""
    service, control = make_service()
    draft1 = submit_draft(service, key="K1")
    po1 = create_po(service, draft1)
    control.submit(po1.approval_id, PLANNER)
    rejected = service.reject_po(po1.po_id, PM_ALICE)
    assert rejected.intent_released is True

    result2 = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result2.status is SubmitStatus.CREATED
    draft2 = result2.draft

    stale = service.release_intent(po1.po_id, PLANNER)
    assert stale.released is False
    again = service.release_intent(po1.po_id, PLANNER)
    assert again.released is False

    # D2 意图仍被占用：新键 K3 不得新建 D3。
    occupied = service.submit_draft(
        PLANNER,
        idempotency_key="K3",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert occupied.status is SubmitStatus.DUPLICATE_INTENT
    assert occupied.draft == draft2
    assert service.drafts.count(identity=PLANNER) == 2

    po2 = create_po(service, draft2)
    assert po2.status is PoStatus.PENDING_APPROVAL
    active = [
        order
        for order in service.orders_for(PLANNER)
        if order.status is PoStatus.PENDING_APPROVAL
    ]
    assert active == [po2]
    assert service.get_by_key("K3", identity=PLANNER) is None


def test_acc213_stale_release_of_cancelled_po_keeps_new_draft_occupied():
    """取消自动释放后提交 D2，再对旧 PO1 调 release_intent 不得放行第二张有效 PO。"""
    service, control = make_service()
    draft1 = submit_draft(service, key="K1")
    po1 = create_po(service, draft1)
    cancelled = service.cancel_po(po1.po_id, PLANNER)
    assert cancelled.intent_released is True

    result2 = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result2.status is SubmitStatus.CREATED
    draft2 = result2.draft

    stale = service.release_intent(po1.po_id, PLANNER)
    assert stale.released is False
    assert service.release_intent(po1.po_id, PLANNER).released is False

    occupied = service.submit_draft(
        PLANNER,
        idempotency_key="K3",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert occupied.status is SubmitStatus.DUPLICATE_INTENT
    assert occupied.draft == draft2
    assert service.drafts.count(identity=PLANNER) == 2

    po2 = create_po(service, draft2)
    active = [
        order
        for order in service.orders_for(PLANNER)
        if order.status is PoStatus.PENDING_APPROVAL
    ]
    assert active == [po2]
    # 旧键重放仍返回已取消的同一 PO，不新建。
    old_replay = create_po(service, draft1)
    assert old_replay.po_id == po1.po_id
    assert old_replay.status is PoStatus.CANCELLED


def test_acc213_direct_draft_release_requires_draft_id_and_blocks_duplicate_active_po():
    """公开草稿存储不得在未指明草稿编号时释放意图，且同意图始终只有一张有效 PO。"""
    service, control = make_service()

    # 即使意图尚未占用，任何不指明草稿编号的释放调用也必须拒绝并可读说明。
    with pytest.raises(OrderInputError) as exc_info:
        service.drafts.release_intent(
            sku=SKU, observation_date=OBSERVATION, scope=SCOPE
        )
    message = str(exc_info.value)
    assert "draft_id" in message or "草稿编号" in message
    assert "拒绝" in message

    draft1 = submit_draft(service, key="K1")
    po1 = create_po(service, draft1)
    control.submit(po1.approval_id, PLANNER)
    rejected = service.reject_po(po1.po_id, PM_ALICE)
    assert rejected.intent_released is True

    result2 = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result2.status is SubmitStatus.CREATED
    draft2 = result2.draft

    for extra in ({}, {"draft_id": None}, {"draft_id": "   "}):
        with pytest.raises(OrderInputError):
            service.drafts.release_intent(
                sku=SKU,
                observation_date=OBSERVATION,
                scope=SCOPE,
                **extra,
            )

    occupied = service.submit_draft(
        PLANNER,
        idempotency_key="K3",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert occupied.status is SubmitStatus.DUPLICATE_INTENT
    assert occupied.draft == draft2

    po2 = create_po(service, draft2)
    assert po2.status is PoStatus.PENDING_APPROVAL

    # 即使显式给出当前草稿编号，存在有效采购单时也不得经公开草稿存储释放意图。
    with pytest.raises(OrderStateError) as blocked:
        service.drafts.release_intent(
            sku=SKU,
            observation_date=OBSERVATION,
            scope=SCOPE,
            draft_id=draft2.draft_id,
        )
    assert "有效采购单" in str(blocked.value)

    again = service.submit_draft(
        PLANNER,
        idempotency_key="K4",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert again.status is SubmitStatus.DUPLICATE_INTENT
    assert again.draft == draft2
    active = [
        order
        for order in service.orders_for(PLANNER)
        if order.status is PoStatus.PENDING_APPROVAL
    ]
    assert active == [po2]
    assert service.count(identity=PLANNER) == 2


def test_acc213_execute_approved_confirms_and_blocks_cancel_and_release():
    """execute_approved 写入成功后进入 confirmed、记录回执，禁止取消与释放意图。"""
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)

    erp = SimulatedErp()
    executed = service.execute_approved(po.po_id, PLANNER, erp_writer=erp.write)
    assert executed.state is ApprovalState.EXECUTED
    assert len(erp.writes) == 1
    assert service.erp_writes == 1

    confirmed = service.get(po.po_id, identity=PLANNER)
    assert confirmed.status is PoStatus.CONFIRMED
    assert confirmed.erp_receipt is not None
    assert getattr(confirmed.erp_receipt, "status", None) == "confirmed"
    assert getattr(confirmed.erp_receipt, "po_id", None) == po.po_id

    before_cancel = control.records
    with pytest.raises(OrderStateError):
        service.cancel_po(po.po_id, PLANNER)
    assert service.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    assert control.records == before_cancel
    assert all(r.action_type != "po_cancel" for r in control.records)

    release = service.release_intent(po.po_id, PLANNER)
    assert release.released is False
    with pytest.raises(OrderStateError):
        service.drafts.release_intent(
            sku=SKU,
            observation_date=OBSERVATION,
            scope=SCOPE,
            draft_id=draft.draft_id,
        )

    blocked = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert blocked.status is SubmitStatus.DUPLICATE_INTENT
    assert service.drafts.count(identity=PLANNER) == 1
    assert service.count(identity=PLANNER) == 1


def test_acc213_in_flight_execute_complete_blocks_cancel_and_release():
    """claim→execute_approved→complete 写入成功后同样进入 confirmed，取消与释放被拒。"""
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)
    claimed = service.claim_erp_write(po.po_id, PLANNER)
    assert claimed.erp_in_flight is True

    erp = SimulatedErp()
    service.execute_approved(po.po_id, PLANNER, erp_writer=erp.write)
    assert len(erp.writes) == 1
    assert service.erp_writes == 1
    completed = service.complete_erp_write(po.po_id, PLANNER)
    assert completed.erp_in_flight is False

    confirmed = service.get(po.po_id, identity=PLANNER)
    assert confirmed.status is PoStatus.CONFIRMED
    assert confirmed.erp_receipt is not None
    assert getattr(confirmed.erp_receipt, "status", None) == "confirmed"

    before_cancel = control.records
    with pytest.raises(OrderStateError):
        service.cancel_po(po.po_id, PLANNER)
    assert service.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    assert control.records == before_cancel
    assert all(r.action_type != "po_cancel" for r in control.records)

    release = service.release_intent(po.po_id, PLANNER)
    assert release.released is False
    with pytest.raises(OrderStateError):
        service.drafts.release_intent(
            sku=SKU,
            observation_date=OBSERVATION,
            scope=SCOPE,
            draft_id=draft.draft_id,
        )

    blocked = service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert blocked.status is SubmitStatus.DUPLICATE_INTENT
    assert service.drafts.count(identity=PLANNER) == 1
    assert service.count(identity=PLANNER) == 1


def test_acc213_default_call_without_draft_supplier_is_rejected_without_writes():
    """不传草稿供应商的默认调用不得静默跳过供应商一致性校验。"""
    service, control = make_service()
    draft = submit_draft(service, key="K1")

    for extra in ({}, {"draft_supplier_id": None}, {"draft_supplier_id": "   "}):
        with pytest.raises(PoCreationError) as exc_info:
            service.create_po(
                draft,
                PLANNER,
                supplier_id=SUPPLIER_C,
                unit_price=Decimal("20"),
                **extra,
            )
        message = str(exc_info.value)
        assert "草稿供应商" in message or "供应商" in message
        assert "拒绝" in message

    assert service.count(identity=PLANNER) == 0
    assert control.records == ()
    assert service.erp_writes == 0


def test_acc213_cancel_records_ledger_and_blocks_execute_after_approval():
    """取消已批准 PO：账本留取消记录，取消后直接经控制面执行被拒绝且无 ERP 写入。"""
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)

    cancelled = service.cancel_po(po.po_id, PLANNER, reason="计划变更")
    assert cancelled.status is PoStatus.CANCELLED

    records = control.records
    cancel_rows = [r for r in records if r.action_type == "po_cancel"]
    assert len(cancel_rows) == 1
    assert cancel_rows[0].outcome == "cancelled"
    assert cancel_rows[0].object_ref == po.po_id
    assert cancel_rows[0].approval_id == po.approval_id
    assert cancel_rows[0].idempotency_key == "K1"

    erp = SimulatedErp()
    before = control.records
    with pytest.raises(OrderStateError) as exc_info:
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    assert "已终止" in str(exc_info.value) or "取消" in str(exc_info.value)
    with pytest.raises(OrderStateError):
        service.execute_approved(po.po_id, PLANNER, erp_writer=erp.write)

    assert erp.writes == []
    assert service.erp_writes == 0
    assert control.records == before
    assert all(r.action_type != "erp_write" for r in control.records)
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert service.get(po.po_id, identity=PLANNER).status is PoStatus.CANCELLED


def test_acc213_cancel_draft_po_blocks_execute_even_after_later_approval():
    """DRAFT 阶段取消后，即使审批随后提交并批准，执行仍被守卫拒绝且无 ERP 写入。"""
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)
    service.cancel_po(po.po_id, PLANNER)

    erp = SimulatedErp()
    with pytest.raises(OrderStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)
    with pytest.raises(OrderStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)

    assert erp.writes == []
    assert service.erp_writes == 0
    assert control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert [r.action_type for r in control.records] == [
        "po_create",
        "po_cancel",
        "approval_submit",
        "approval_approve",
    ]


def _noop_hook(*args, **kwargs):
    return None


def test_acc213_bound_control_plane_hooks_cannot_be_rebound():
    """已绑定的控制面不得被公开方法重绑为无操作守卫。"""
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)
    service.cancel_po(po.po_id, PLANNER)

    with pytest.raises(OrderInputError) as exc_info:
        control.bind_erp_write_hooks(guard=_noop_hook, observer=_noop_hook)
    message = str(exc_info.value)
    assert "已绑定" in message or "重复" in message or "接管" in message

    erp = SimulatedErp()
    with pytest.raises(OrderStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    assert erp.writes == []
    assert service.erp_writes == 0


def test_acc213_bound_control_plane_cannot_be_taken_over_by_second_service():
    """已绑定到某个服务的控制面不得被第二个 OrderService 接管并架空守卫。"""
    registry = make_registry()
    service1 = OrderService(erp_registry=registry, clock=stepping_clock())
    control = service1.control
    draft = submit_draft(service1, key="K1")
    po = create_po(service1, draft)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)
    service1.cancel_po(po.po_id, PLANNER)

    with pytest.raises(OrderInputError) as exc_info:
        OrderService(
            erp_registry=registry,
            control=control,
            clock=stepping_clock(),
        )
    message = str(exc_info.value)
    assert "已绑定" in message or "重复" in message or "接管" in message

    erp = SimulatedErp()
    with pytest.raises(OrderStateError):
        control.execute(po.approval_id, PLANNER, erp_writer=erp.write)
    assert erp.writes == []
    assert service1.erp_writes == 0


def test_unguarded_plain_control_plane_is_rejected():
    """不接受未绑定采购单守卫的普通控制面，避免绕过取消/终止拦截。"""
    registry = make_registry()
    with pytest.raises(OrderInputError) as exc_info:
        OrderService(
            erp_registry=registry,
            control=make_control(registry, clock=stepping_clock()),
            clock=stepping_clock(),
        )
    assert "守卫" in str(exc_info.value) or "控制面" in str(exc_info.value)


def test_claim_erp_write_requires_approved_state_and_scope():
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    po = create_po(service, draft)

    with pytest.raises(OrderStateError):
        service.claim_erp_write(po.po_id, PLANNER)
    control.submit(po.approval_id, PLANNER)
    control.approve(po.approval_id, PM_ALICE)
    with pytest.raises(PermissionDenied):
        service.claim_erp_write(po.po_id, OUTSIDER)
    with pytest.raises(PermissionDenied):
        service.claim_erp_write(po.po_id, VIEWER)
    claimed = service.claim_erp_write(po.po_id, PLANNER)
    assert claimed.erp_in_flight is True
    with pytest.raises(OrderStateError):
        service.claim_erp_write(po.po_id, PLANNER)
    completed = service.complete_erp_write(po.po_id, PLANNER)
    assert completed.erp_in_flight is False
    with pytest.raises(OrderStateError):
        service.complete_erp_write(po.po_id, PLANNER)


# ---------------------------------------------------------------------------
# ADR-0004：停止原因、其他命中与提示可回读，停止时无建单和 ERP 写入
# ---------------------------------------------------------------------------


def _all_stop_input(draft: Draft | None = None) -> StopCheckInput:
    draft = draft or Draft(
        draft_id="D1",
        idempotency_key="K1",
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
        quantity=240,
    )
    return StopCheckInput(
        sales_windows=None,
        on_hand=-1,
        fba=0,
        carton=0,
        cargo_value_cny=Decimal("600000"),
        budget_cny=Decimal("500000"),
        suggested_qty=230,
        idempotency_key="K1",
        existing_draft=draft,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
        candidate_suppliers=[SupplierCandidate("SUP-X", "blocked")],
    )


def test_adr0004_multi_reason_stop_audit_is_readable_without_writes():
    service, control = make_service()
    result = detect_stops(_all_stop_input())
    assert result.stop_reason is StopReason.MISSING_SALES
    expected_others = (
        StopReason.NEGATIVE_INVENTORY,
        StopReason.INVALID_CARTON,
        StopReason.BUDGET_CONFLICT,
        StopReason.IDEMPOTENCY_CONFLICT,
        StopReason.NO_COMPLIANT_SUPPLIER,
    )
    assert result.other_reasons == expected_others

    audit = service.record_replenishment_stop("RUN-001", result)

    assert isinstance(audit, StopAudit)
    assert audit.run_id == "RUN-001"
    assert audit.stop_reason == "missing_sales"
    assert audit.other_reasons == tuple(reason.value for reason in expected_others)
    assert audit.message == result.message
    assert audit.approval_id is None
    assert audit.created_at is not None and audit.created_at.tzinfo is not None
    assert service.get_stop_audit("RUN-001") == audit
    assert service.stop_audits == (audit,)

    records = control.records
    assert len(records) == 1
    record = records[0]
    assert record.action_type == "replenishment_calc"
    assert record.outcome == "stop"
    assert record.object_ref == "RUN-001"
    assert record.approval_id is None
    assert audit.ledger_record_id == record.record_id

    # 停止不产生草稿、PO 或 ERP 写入。
    assert service.drafts.count(identity=PLANNER) == 0
    assert service.count(identity=PLANNER) == 0
    assert service.erp_writes == 0
    assert all(r.action_type != "erp_write" for r in records)
    assert all(r.action_type != "po_create" for r in records)


def test_adr0004_stopped_run_blocks_po_creation_without_writes():
    service, control = make_service()
    draft = submit_draft(service, key="K1")
    result = detect_stops(_all_stop_input(draft))
    audit = service.record_replenishment_stop("RUN-STOP", result)
    before_records = control.records

    with pytest.raises(OrderStoppedError) as exc_info:
        create_po(service, draft, run_id="RUN-STOP")

    message = str(exc_info.value)
    assert audit.message in message or result.message in message
    assert service.count(identity=PLANNER) == 0
    assert service.drafts.count(identity=PLANNER) == 1
    assert control.records == before_records
    assert service.erp_writes == 0


@pytest.mark.parametrize("detail", [
    "buyer@example.invalid", "Authorization: Bearer sample-only",
    "api_key=sample-only", "电话 13800000000", "密码：sample-only",
])
def test_q176_stop_audit_does_not_store_sensitive_details(detail):
    service, _ = make_service()
    stop = StopResult(
        status=StopStatus.STOPPED,
        stop_reason=StopReason.INVALID_CARTON,
        message=f"箱规为 0，{detail}，请复核",
        other_reasons=(), issues=(), suggested_qty=240,
    )
    audit = service.record_replenishment_stop("RUN-SAFE", stop)
    assert "已脱敏" in audit.message
    assert detail.split()[-1] not in audit.message
    assert "sample-only" not in audit.message
    assert service.get_stop_audit("RUN-SAFE") == audit
    assert service.record_replenishment_stop("RUN-SAFE", stop) == audit
    assert audit.stop_reason == StopReason.INVALID_CARTON.value
    assert service.erp_writes == 0


def test_adr0004_stop_message_is_sanitized_and_bounded():
    service, control = make_service()
    noisy = StopResult(
        status=StopStatus.STOPPED,
        stop_reason=StopReason.INVALID_CARTON,
        message="箱规为 0\n\t请复核\x00，停止补货（invalid_carton）",
        other_reasons=(),
        issues=(),
        suggested_qty=240,
    )

    audit = service.record_replenishment_stop("RUN-NOISY", noisy)

    assert "\n" not in audit.message
    assert "\t" not in audit.message
    assert "\x00" not in audit.message
    assert "箱规为 0" in audit.message
    assert "请复核" in audit.message
    assert "invalid_carton" in audit.message
    assert service.get_stop_audit("RUN-NOISY") == audit

    long_result = replace(
        noisy, message="长" * 800, stop_reason=StopReason.BUDGET_CONFLICT
    )
    long_audit = service.record_replenishment_stop("RUN-LONG", long_result)
    assert len(long_audit.message) <= 500
    assert len(control.records) == 2


def test_adr0004_stop_record_validation_and_idempotent_replay():
    service, control = make_service()
    ok = StopResult(
        status=StopStatus.OK,
        stop_reason=None,
        message=None,
        other_reasons=(),
        issues=(),
        suggested_qty=240,
    )
    with pytest.raises(OrderInputError):
        service.record_replenishment_stop("RUN-OK", ok)
    with pytest.raises(OrderInputError):
        service.record_replenishment_stop("", replace(ok, status=StopStatus.STOPPED, stop_reason=StopReason.MISSING_SALES, message="销量缺失"))

    noisy = StopResult(
        status=StopStatus.STOPPED,
        stop_reason=StopReason.INVALID_CARTON,
        message="箱规缺失，停止补货（invalid_carton）",
        other_reasons=(),
        issues=(),
        suggested_qty=240,
    )
    first = service.record_replenishment_stop("RUN-IDEM", noisy)
    replay = service.record_replenishment_stop("RUN-IDEM", noisy)
    assert replay == first
    assert len(control.records) == 1

    changed = replace(noisy, message="箱规为 0，停止补货（invalid_carton）")
    with pytest.raises(OrderInputError):
        service.record_replenishment_stop("RUN-IDEM", changed)
    assert service.get_stop_audit("RUN-IDEM") == first
    assert len(control.records) == 1


def test_adr0004_stop_record_requires_policy_version():
    registry = make_registry()
    service = OrderService(
        erp_registry=registry, policy_version=None, clock=stepping_clock()
    )
    control = service.control
    result = detect_stops(_all_stop_input())

    with pytest.raises(PolicyVersionError):
        service.record_replenishment_stop("RUN-NO-POLICY", result)

    assert service.get_stop_audit("RUN-NO-POLICY") is None
    assert control.records == ()
