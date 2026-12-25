"""执行获批采购单并核对模拟 ERP 回执（T-309，FR-028、FR-029、FR-033）。

执行入口与守卫（Q-177 硬性接入约束，详见包说明与复核清单）：
- 采购单 ERP 写入只经已绑定守卫的 ``service.execute_approved(...)`` 或
  ``service.control.execute(...)``；不得直接调用未绑定的基类方法
  （如 ``ControlPlane.execute(service.control, ...)``），不得访问或改写
  T-308 / T-307 的私有属性。
- 原始审批路径（未修改采购单）：取消后基础 PO 为 ``cancelled``，经
  ``service.control.execute`` / ``service.execute_approved`` 的写入由
  T-308 守卫以 ``OrderStateError`` 拦截，不写 ERP、不改审批状态、不追加
  账本（Q-174）。
- 本服务入口 ``ErpPurchaseService.execute``：对取消（含修改后取消再批准）、
  failed、回执不明等，在调用上游前按执行层视图/唯一回执拦截或复用；同键
  并发写入经本服务写锁序列化，首次由 ``ControlPlane.execute`` 唯一追加成功
  ``erp_write``，其余返回同一回执并各追加一条 ``duplicate`` 记录
  （ACC-025、ADR-0004、Q-081）。
- 回执不明保留在途（不释放意图），先按同键核查再复用或补写一次；明确拒绝
  在本服务视图记 failed 并保留原审批与拒绝回执（Q-026、Q-053）。两者都不
  标已执行。

执行层视图与上游同步边界：
- T-308 ``OrderService`` 的公开接口不暴露 failed 终态与修改数量重审迁移，
  本服务在内存中维护 ``OrderOverlay`` 叠加字段，并通过本服务查询返回带叠加
  的不可变 ``PurchaseOrder`` 视图；不改写上游内部状态。
- 修改后驳回：本服务先拒绝当前新审批，再调用 T-308 ``order_service.reject_po``
  同步基础状态为 rejected 并尝试释放意图；若驳回人对原审批链无节点授权，
  该同步失败，基础状态仍为 pending_approval（已知缺口）。
- 已知上游缺口（需授权修改 T-308，本任务不改已验收文件；由
  ``tests/supply/erp/test_upstream_gaps.py`` 显式固定当前行为）：
  1. 修改后新审批未注册到 T-308 控制面守卫映射：修改后取消再批准的
     ``new_approval_id`` 经 ``service.control.execute(...)`` 可绕过守卫写入；
  2. 修改后旧审批仍为 APPROVED 且基础 PO 仍为 pending_approval：经
     ``service.control.execute(old_approval_id, ...)`` 或
     ``order_service.execute_approved(po_id, ...)`` 可按旧数量写入；
  3. 基础 PO 未同步为 failed：failed 单可经上述两个入口再次写入；且上游
     ``order_service.cancel_po`` / ``order_service.reject_po`` 均可将基础 PO
     置 cancelled/rejected 并释放意图、允许同意图新键草稿创建，执行层视图
     仍为 failed（违反 Q-053 与 ACC-214；本服务 cancel/reject/release_intent
     入口按视图拦截）；
  4. 修改重审成功后基础 PO 仍为 pending_approval、erp_receipt 为空、
     order_service.erp_writes 为 0：上游 ``order_service.cancel_po`` 或
     ``order_service.reject_po`` 均可取消/驳回基础并释放意图、创建同意图新键
     草稿（违反 Q-053 与 ACC-025 意图绑定），本服务视图仍为 confirmed 与
     上游快照分叉（本服务 cancel/reject 入口按视图拦截）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from threading import RLock

from access.scope import (
    Action,
    ControlledIdentity,
    ErpRegistry,
    MissingErpMapping,
    PermissionDenied,
    authorize,
)
from access.scope.identity import require_identity
from supply.approval import (
    ApprovalForm,
    ApprovalState,
    ApprovalStateError,
    ControlPlane,
    LedgerActionType,
    LedgerOutcome,
)
from supply.orders import (
    TERMINATED_PO_STATUSES,
    ErpReceipt,
    IntentRelease,
    OrderError,
    OrderInputError,
    OrderService,
    OrderStateError,
    PoStatus,
    PurchaseOrder,
)
from supply.policy import (
    POLICY_RELEASE,
    ActionType,
    PolicyOutcome,
    RiskLevel,
    assess_risk,
)
from supply.route import decide_approval_route

from .models import (
    DEFAULT_CONFIRMED_MESSAGE,
    ERP_WRITE_UNKNOWN_OUTCOME,
    PO_MODIFIED_OUTCOME,
    PO_MODIFY_ACTION,
    ErpInputError,
    ErpOrderRecord,
    ErpReceiptUnknown,
    ErpRejected,
    OrderOverlay,
)
from .simulated import LocalSimulatedErp

__all__ = ["ErpPurchaseService"]

_KEEP = object()


def _unapproved_message(state: ApprovalState) -> str:
    if state is ApprovalState.DRAFT:
        return "未批准即执行被拒绝：审批单状态为 DRAFT，禁止跳步执行"
    if state is ApprovalState.PENDING:
        return "未批准即执行被拒绝：审批单状态为 PENDING，禁止跳步执行"
    if state is ApprovalState.REJECTED:
        return "审批单已驳回且为终态，须新建审批单，不能执行（当前状态 REJECTED）"
    if state is ApprovalState.EXECUTED:
        return "审批单已执行，不能重复执行（当前状态 EXECUTED）"
    return f"未批准即执行被拒绝：审批单状态为 {state.value}，禁止执行"


class ErpPurchaseService:
    """获批采购单模拟 ERP 执行与回执核对服务（T-309）。"""

    def __init__(
        self,
        order_service: OrderService,
        erp: LocalSimulatedErp | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(order_service, OrderService):
            raise ErpInputError("必须提供已验收的 T-308 OrderService 采购单服务")
        if erp is None:
            erp = LocalSimulatedErp(clock=clock)
        elif not isinstance(erp, LocalSimulatedErp):
            raise ErpInputError("模拟 ERP 必须为 LocalSimulatedErp 实例")
        self._lock = RLock()
        self._order_service = order_service
        self._erp = erp
        self._overlays: dict[str, OrderOverlay] = {}

    # ------------------------------------------------------------------
    # 只读属性与查询
    # ------------------------------------------------------------------

    @property
    def order_service(self) -> OrderService:
        """共享的 T-308 采购单服务（保留其释放守卫与控制面守卫）。"""
        return self._order_service

    @property
    def control(self) -> ControlPlane:
        """与采购单服务绑定的受控控制面（只应经 guard 入口执行）。"""
        return self._order_service.control

    @property
    def erp(self) -> LocalSimulatedErp:
        """本地模拟 ERP 实例。"""
        return self._erp

    @property
    def erp_registry(self) -> ErpRegistry:
        """受控 ERP 授权表。"""
        return self._order_service.erp_registry

    @property
    def erp_writes(self) -> int:
        """模拟 ERP 中已成功落库的唯一采购单数量。"""
        return len(self._erp.records)

    def get(
        self, po_id: object, *, identity: ControlledIdentity | None
    ) -> PurchaseOrder | None:
        """按编号查询当前身份可读的采购单执行层视图。"""
        with self._lock:
            base = self._order_service.get(po_id, identity=identity)
            if base is None:
                return None
            return self._view_locked(base)

    def get_by_key(
        self, idempotency_key: object, *, identity: ControlledIdentity | None
    ) -> PurchaseOrder | None:
        """按幂等键查询当前身份可读的采购单执行层视图。"""
        with self._lock:
            base = self._order_service.get_by_key(
                idempotency_key, identity=identity
            )
            if base is None:
                return None
            return self._view_locked(base)

    def get_by_approval(
        self, approval_id: object, *, identity: ControlledIdentity | None
    ) -> PurchaseOrder | None:
        """按当前或历史审批引用查询采购单视图。"""
        with self._lock:
            base = self._order_service.get_by_approval(
                approval_id, identity=identity
            )
            if base is not None:
                return self._view_locked(base)
            if not isinstance(approval_id, str) or not approval_id.strip():
                return None
            for candidate in self._order_service.orders_for(identity):
                overlay = self._overlays.get(candidate.po_id)
                if overlay is not None and overlay.approval_id == approval_id:
                    return self._view_locked(candidate)
            return None

    def orders_for(
        self, identity: ControlledIdentity | None
    ) -> tuple[PurchaseOrder, ...]:
        """返回当前身份可读的采购单视图（按创建顺序）。"""
        with self._lock:
            return tuple(
                self._view_locked(base)
                for base in self._order_service.orders_for(identity)
            )

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _require_order_locked(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> PurchaseOrder:
        identity = require_identity(actor)
        base = self._order_service.get(po_id, identity=identity)
        if base is None:
            raise PermissionDenied("采购单不存在或当前身份无权访问，操作被拒绝")
        return base

    def _require_run_order_locked(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> PurchaseOrder:
        identity = require_identity(actor)
        authorize(identity, Action.RUN)
        base = self._order_service.get(po_id, identity=identity)
        if base is None:
            raise PermissionDenied("采购单不存在或当前身份无权访问，操作被拒绝")
        return base

    def _current_approval_id_locked(self, base: PurchaseOrder) -> str:
        overlay = self._overlays.get(base.po_id)
        return overlay.approval_id if overlay is not None else base.approval_id

    def _view_locked(self, base: PurchaseOrder) -> PurchaseOrder:
        overlay = self._overlays.get(base.po_id)
        if overlay is None:
            return base
        changes: dict[str, object] = {}
        if overlay.status is not None and overlay.status != base.status:
            changes["status"] = overlay.status
        if overlay.receipt is not None and overlay.receipt is not base.erp_receipt:
            changes["erp_receipt"] = overlay.receipt
        if overlay.approval_id != base.approval_id:
            changes["approval_id"] = overlay.approval_id
        if overlay.qty is not None and overlay.qty != base.qty:
            changes["qty"] = overlay.qty
        if overlay.total is not None and overlay.total != base.total:
            changes["total"] = overlay.total
        if (
            overlay.risk_level is not None
            and overlay.risk_level is not base.risk_level
        ):
            changes["risk_level"] = overlay.risk_level
        if (
            overlay.required_approvers is not None
            and overlay.required_approvers != base.required_approvers
        ):
            changes["required_approvers"] = overlay.required_approvers
        if (
            overlay.suggestion_route is not None
            and overlay.suggestion_route != base.suggestion_route
        ):
            changes["suggestion_route"] = overlay.suggestion_route
        return replace(base, **changes) if changes else base

    def _store_overlay_locked(
        self,
        base: PurchaseOrder,
        *,
        approval_id: str,
        status: PoStatus | None = None,
        receipt: object = _KEEP,
        receipt_unknown: bool | None = None,
        unknown_message: object = _KEEP,
        qty: int | None = None,
        total: Decimal | None = None,
        risk_level: RiskLevel | None = None,
        required_approvers: tuple[str, ...] | None = None,
        suggestion_route: str | None = None,
        revised: bool | None = None,
        revision_count: int | None = None,
    ) -> OrderOverlay:
        previous = self._overlays.get(base.po_id)
        if previous is None:
            previous = OrderOverlay(
                po_id=base.po_id,
                approval_id=base.approval_id,
                qty=base.qty,
                total=base.total,
                risk_level=base.risk_level,
                required_approvers=base.required_approvers,
                suggestion_route=base.suggestion_route,
            )
        updated = replace(
            previous,
            approval_id=approval_id,
            status=status if status is not None else previous.status,
            receipt=previous.receipt if receipt is _KEEP else receipt,
            receipt_unknown=(
                previous.receipt_unknown
                if receipt_unknown is None
                else receipt_unknown
            ),
            unknown_message=(
                previous.unknown_message
                if unknown_message is _KEEP
                else unknown_message
            ),
            qty=previous.qty if qty is None else qty,
            total=previous.total if total is None else total,
            risk_level=previous.risk_level if risk_level is None else risk_level,
            required_approvers=(
                previous.required_approvers
                if required_approvers is None
                else required_approvers
            ),
            suggestion_route=(
                previous.suggestion_route
                if suggestion_route is None
                else suggestion_route
            ),
            revised=previous.revised if revised is None else revised,
            revision_count=(
                previous.revision_count
                if revision_count is None
                else revision_count
            ),
        )
        self._overlays[base.po_id] = updated
        return updated

    def _record_duplicate_locked(
        self, base: PurchaseOrder, overlay: OrderOverlay | None, approval_id: str
    ) -> None:
        risk_level = (
            overlay.risk_level
            if overlay is not None and overlay.risk_level is not None
            else base.risk_level
        )
        self._order_service.control.record_action(
            LedgerActionType.ERP_WRITE,
            object_ref=base.po_id,
            outcome=LedgerOutcome.DUPLICATE,
            risk_level=risk_level,
            approval_id=approval_id,
            idempotency_key=base.idempotency_key,
        )

    def _record_erp_ledger_locked(
        self,
        base: PurchaseOrder,
        approval_id: str,
        outcome: object,
        risk_level: RiskLevel | None,
    ) -> None:
        self._order_service.control.record_action(
            LedgerActionType.ERP_WRITE,
            object_ref=base.po_id,
            outcome=outcome,
            risk_level=risk_level,
            approval_id=approval_id,
            idempotency_key=base.idempotency_key,
        )

    def _complete_if_in_flight_locked(
        self, po_id: str, actor: ControlledIdentity
    ) -> None:
        try:
            base = self._order_service.get(po_id, identity=actor)
            if base is None or not base.erp_in_flight:
                return
            self._order_service.complete_erp_write(po_id, actor)
        except Exception:  # noqa: BLE001 - 异常收尾不得覆盖原始失败
            return

    # ------------------------------------------------------------------
    # 审批流转包装（只操作当前生效审批单）
    # ------------------------------------------------------------------

    def submit(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> ApprovalForm:
        """提交当前生效审批单（DRAFT → PENDING）。"""
        with self._lock:
            base = self._require_order_locked(po_id, actor)
            approval_id = self._current_approval_id_locked(base)
            return self._order_service.control.submit(approval_id, actor)

    def approve(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> ApprovalForm:
        """按当前节点批准当前生效审批单（发起人不得自审）。"""
        with self._lock:
            base = self._require_order_locked(po_id, actor)
            approval_id = self._current_approval_id_locked(base)
            return self._order_service.control.approve(approval_id, actor)

    def reject(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> PurchaseOrder:
        """驳回采购单当前审批并返回状态视图；不写 ERP。"""
        with self._lock:
            base = self._require_order_locked(po_id, actor)
            view = self._view_locked(base)
            if view.status is not PoStatus.PENDING_APPROVAL:
                raise OrderStateError(
                    f"采购单状态为 {view.status.value}，不能驳回"
                )
            overlay = self._overlays.get(base.po_id)
            current_approval_id = (
                overlay.approval_id if overlay is not None else base.approval_id
            )
            if overlay is not None and overlay.approval_id != base.approval_id:
                self._order_service.control.reject(current_approval_id, actor)
                try:
                    # 用 T-308 公开 reject_po 同步基础状态为 rejected 并释放意图；
                    # 该接口会驳回基础 PO 原审批引用（历史审批），属于公开接口的
                    # 副作用，T-308 提供按当前审批同步的接口前须保留。
                    synced = self._order_service.reject_po(po_id, actor)
                except PermissionDenied:
                    # 原审批链不包含当前驳回人的节点授权时，公开接口无法完成
                    # 基础状态同步，保留 pending；缺口由模块说明与测试显式固定。
                    self._store_overlay_locked(
                        base,
                        approval_id=current_approval_id,
                        status=PoStatus.REJECTED,
                    )
                    return self._view_locked(base)
                self._store_overlay_locked(
                    base,
                    approval_id=current_approval_id,
                    status=synced.status,
                )
                return self._view_locked(synced)
            updated = self._order_service.reject_po(po_id, actor)
            if overlay is not None:
                self._store_overlay_locked(
                    base,
                    approval_id=current_approval_id,
                    status=updated.status,
                )
            return self._view_locked(updated)

    def cancel(
        self,
        po_id: object,
        actor: ControlledIdentity | None,
        *,
        reason: object = None,
    ) -> PurchaseOrder:
        """取消待批采购单（Q-174：不自动驳回审批，不写 ERP）。"""
        with self._lock:
            base = self._require_order_locked(po_id, actor)
            view = self._view_locked(base)
            if view.status is not PoStatus.PENDING_APPROVAL:
                raise OrderStateError(
                    f"采购单状态为 {view.status.value}，不能取消"
                )
            updated = self._order_service.cancel_po(
                po_id, actor, reason=reason
            )
            overlay = self._overlays.get(base.po_id)
            if overlay is not None:
                self._store_overlay_locked(
                    base,
                    approval_id=overlay.approval_id,
                    status=updated.status,
                )
            return self._view_locked(updated)

    def release_intent(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> IntentRelease:
        """按 Q-053 委托采购单服务尝试释放采购意图。"""
        with self._lock:
            return self._order_service.release_intent(po_id, actor)

    def modify_po(
        self,
        po_id: object,
        actor: ControlledIdentity | None,
        *,
        quantity: object,
    ) -> PurchaseOrder:
        """修改已批准采购单数量并回到 pending_approval，新建审批单重审。

        FR-029 / Q-026：修改订单须重审；FR-032：修改后须新建审批单。
        旧审批单保留为历史，不删除；新审批单从 DRAFT 开始，须重新提交并
        由各节点依次批准。存在在途或回执不明写入时禁止修改。
        """
        with self._lock:
            base = self._require_run_order_locked(po_id, actor)
            view = self._view_locked(base)
            if view.status is not PoStatus.PENDING_APPROVAL:
                raise OrderStateError(
                    f"采购单状态为 {view.status.value}，不能修改数量"
                )
            overlay = self._overlays.get(base.po_id)
            if base.erp_in_flight or (
                overlay is not None and overlay.receipt_unknown
            ):
                raise OrderStateError(
                    "存在在途或回执不明的 ERP 写入，禁止修改采购单"
                )
            if (
                isinstance(quantity, bool)
                or not isinstance(quantity, int)
                or quantity <= 0
            ):
                raise OrderInputError("采购数量 quantity 必须是正整数")
            current_approval_id = (
                overlay.approval_id if overlay is not None else base.approval_id
            )
            current_approval = self._order_service.control.get_approval(
                current_approval_id
            )
            if current_approval.state is not ApprovalState.APPROVED:
                raise OrderStateError(
                    "仅已批准的采购单可以修改数量并重新审批"
                )

            total = base.unit_price * quantity
            route_decision = decide_approval_route(total)
            if route_decision is None:
                raise OrderStateError("货值无效，无法标注建议路由，拒绝修改采购单")
            assessment = assess_risk(total, ActionType.WRITE)
            if assessment.stopped or assessment.risk_level is None:
                raise OrderStateError(
                    assessment.stop_reason or "金额无法完成风险分级，拒绝修改采购单"
                )
            risk_level = assessment.risk_level
            outcome, chain = POLICY_RELEASE.write_approvals[risk_level]
            if outcome not in (
                PolicyOutcome.APPROVAL,
                PolicyOutcome.MULTI_APPROVAL,
            ):
                raise OrderStateError("策略判定非审批路径，拒绝修改采购单")

            identity = require_identity(actor)
            new_approval = self._order_service.control.create_approval(
                initiator=identity,
                required_nodes=chain,
                scope=base.scope,
                object_ref=base.po_id,
                idempotency_key=base.idempotency_key,
                risk_level=risk_level,
            )
            self._order_service.control.record_action(
                PO_MODIFY_ACTION,
                object_ref=base.po_id,
                outcome=PO_MODIFIED_OUTCOME,
                risk_level=risk_level,
                approval_id=new_approval.approval_id,
                idempotency_key=base.idempotency_key,
            )
            self._store_overlay_locked(
                base,
                approval_id=new_approval.approval_id,
                status=PoStatus.PENDING_APPROVAL,
                receipt=None,
                receipt_unknown=False,
                unknown_message=None,
                qty=quantity,
                total=total,
                risk_level=risk_level,
                required_approvers=new_approval.required_approvers,
                suggestion_route=route_decision.route.value,
                revised=True,
                revision_count=(
                    (overlay.revision_count if overlay is not None else 0) + 1
                ),
            )
            return self._view_locked(base)

    # ------------------------------------------------------------------
    # 执行获批采购并核对模拟回执（ACC-015、ACC-025、ACC-214～216）
    # ------------------------------------------------------------------

    def execute(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> ErpReceipt:
        """执行已批准采购单的模拟 ERP 写入并返回唯一回执。

        - 首次写入经已绑定守卫的 ``service.execute_approved`` 或
          ``service.control.execute``；重复调用返回同一回执并记录 duplicate；
        - ERP 明确拒绝返回 rejected 回执、采购单视图 failed，保留审批单，
          不标已执行；
        - 回执不明抛 ``ErpReceiptUnknown``，保留在途与意图，不标已执行，
          后续通过 ``reconcile`` 或再次 ``execute`` 同键核查。
        """
        with self._lock:
            return self._execute_locked(po_id, actor)

    def reconcile(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> ErpReceipt:
        """回执不明时先按同键核查：已有 ERP 记录则复用，否则同键补写一次。"""
        with self._lock:
            base = self._require_run_order_locked(po_id, actor)
            overlay = self._overlays.get(base.po_id)
            if overlay is None or not overlay.receipt_unknown:
                raise OrderStateError(
                    "该采购单没有待核查的回执不明写入，无需同键核查"
                )
            return self._execute_locked(po_id, actor)

    def _execute_locked(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> ErpReceipt:
        base = self._require_run_order_locked(po_id, actor)
        identity = require_identity(actor)
        overlay = self._overlays.get(base.po_id)
        current_approval_id = (
            overlay.approval_id if overlay is not None else base.approval_id
        )

        final_receipt: ErpReceipt | None = None
        if overlay is not None and overlay.receipt is not None:
            final_receipt = overlay.receipt
        elif base.erp_receipt is not None:
            final_receipt = base.erp_receipt
            overlay = self._store_overlay_locked(
                base,
                approval_id=current_approval_id,
                status=base.status,
                receipt=final_receipt,
                receipt_unknown=False,
                unknown_message=None,
            )
        if final_receipt is not None:
            self._record_duplicate_locked(base, overlay, current_approval_id)
            return final_receipt

        view = self._view_locked(base)
        if view.status in TERMINATED_PO_STATUSES:
            raise OrderStateError(
                f"采购单状态为 {view.status.value}，已终止，禁止写入 ERP"
            )
        if view.status is PoStatus.CONFIRMED:
            raise OrderStateError("采购单已确认，禁止重复写入 ERP")
        if view.status is not PoStatus.PENDING_APPROVAL:
            raise OrderStateError(
                f"采购单状态为 {view.status.value}，禁止写入 ERP"
            )
        if (
            isinstance(view.qty, bool)
            or not isinstance(view.qty, int)
            or view.qty <= 0
        ):
            raise OrderStateError("采购数量非法（必须大于 0），禁止写入 ERP")

        approval = self._order_service.control.get_approval(current_approval_id)
        if approval.state is not ApprovalState.APPROVED:
            raise ApprovalStateError(_unapproved_message(approval.state))

        claimed_here = False
        if not base.erp_in_flight:
            base = self._order_service.claim_erp_write(po_id, identity)
            claimed_here = True

        captured: list[ErpOrderRecord] = []

        def _writer(form: ApprovalForm) -> ErpOrderRecord:
            existing = self._erp.lookup_by_key(base.idempotency_key)
            if existing is not None:
                captured.append(existing)
                return existing
            record = self._erp.write_order(view, form)
            captured.append(record)
            return record

        try:
            if overlay is None or overlay.approval_id == base.approval_id:
                self._order_service.execute_approved(
                    po_id, identity, erp_writer=_writer
                )
            else:
                self._order_service.control.execute(
                    current_approval_id, identity, erp_writer=_writer
                )
        except ErpRejected as exc:
            self._complete_if_in_flight_locked(base.po_id, identity)
            receipt = ErpReceipt(
                po_id=base.po_id,
                approval_id=current_approval_id,
                status="rejected",
                message=exc.message,
                erp_result=exc.detail,
            )
            self._record_erp_ledger_locked(
                base,
                current_approval_id,
                LedgerOutcome.REJECTED,
                view.risk_level,
            )
            self._store_overlay_locked(
                base,
                approval_id=current_approval_id,
                status=PoStatus.FAILED,
                receipt=receipt,
                receipt_unknown=False,
                unknown_message=None,
            )
            return receipt
        except ErpReceiptUnknown as exc:
            self._record_erp_ledger_locked(
                base,
                current_approval_id,
                ERP_WRITE_UNKNOWN_OUTCOME,
                view.risk_level,
            )
            self._store_overlay_locked(
                base,
                approval_id=current_approval_id,
                status=PoStatus.PENDING_APPROVAL,
                receipt_unknown=True,
                unknown_message=str(exc),
            )
            raise
        except Exception:
            if claimed_here:
                self._complete_if_in_flight_locked(base.po_id, identity)
            raise

        base_after = self._order_service.get(po_id, identity=identity)
        if base_after is not None and base_after.erp_in_flight:
            self._order_service.complete_erp_write(po_id, identity)
        if (
            (overlay is None or overlay.approval_id == base.approval_id)
            and base_after is not None
            and base_after.erp_receipt is not None
        ):
            receipt = base_after.erp_receipt
        else:
            record = (
                captured[0]
                if captured
                else self._erp.lookup_by_key(base.idempotency_key)
            )
            receipt = ErpReceipt(
                po_id=base.po_id,
                approval_id=current_approval_id,
                status="confirmed",
                message=DEFAULT_CONFIRMED_MESSAGE,
                erp_result=record,
            )
        self._store_overlay_locked(
            base,
            approval_id=current_approval_id,
            status=PoStatus.CONFIRMED,
            receipt=receipt,
            receipt_unknown=False,
            unknown_message=None,
        )
        return receipt
