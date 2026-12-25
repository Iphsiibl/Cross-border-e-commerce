"""T-309 仅通过订单服务的受控入口执行模拟写入，共享采购单和唯一回执。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from access.scope import (
    Action,
    ControlledIdentity,
    ErpRegistry,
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
    OrderService,
    OrderStateError,
    PoStatus,
    PurchaseOrder,
)
from supply.policy import RiskLevel

from .models import (
    ERP_WRITE_UNKNOWN_OUTCOME,
    ErpInputError,
    ErpReceiptUnknown,
    ErpRejected,
)
from .simulated import LocalSimulatedErp

__all__ = ["ErpPurchaseService"]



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
        self._order_service = order_service
        self._erp = erp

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

    def get(self, po_id: object, *, identity: ControlledIdentity | None) -> PurchaseOrder | None:
        return self._order_service.get(po_id, identity=identity)

    def get_by_key(self, idempotency_key: object, *, identity: ControlledIdentity | None) -> PurchaseOrder | None:
        return self._order_service.get_by_key(idempotency_key, identity=identity)

    def get_by_approval(self, approval_id: object, *, identity: ControlledIdentity | None) -> PurchaseOrder | None:
        return self._order_service.get_by_approval(approval_id, identity=identity)

    def orders_for(self, identity: ControlledIdentity | None) -> tuple[PurchaseOrder, ...]:
        return self._order_service.orders_for(identity)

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
        with self._order_service.transaction():
            base = self._require_order_locked(po_id, actor)
            approval_id = base.approval_id
            return self._order_service.control.submit(approval_id, actor)

    def approve(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> ApprovalForm:
        """按当前节点批准当前生效审批单（发起人不得自审）。"""
        with self._order_service.transaction():
            base = self._require_order_locked(po_id, actor)
            approval_id = base.approval_id
            return self._order_service.control.approve(approval_id, actor)

    def reject(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> PurchaseOrder:
        """驳回采购单当前审批并返回状态视图；不写 ERP。"""
        return self._order_service.reject_po(po_id, actor)

    def cancel(
        self,
        po_id: object,
        actor: ControlledIdentity | None,
        *,
        reason: object = None,
    ) -> PurchaseOrder:
        """取消待批采购单（Q-174：不自动驳回审批，不写 ERP）。"""
        return self._order_service.cancel_po(po_id, actor, reason=reason)

    def release_intent(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> IntentRelease:
        """按 Q-053 委托采购单服务尝试释放采购意图。"""
        with self._order_service.transaction():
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
        return self._order_service.revise_quantity(po_id, actor, quantity=quantity)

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
        with self._order_service.transaction():
            return self._execute_locked(po_id, actor)

    def reconcile(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> ErpReceipt:
        """回执不明时先按同键核查：已有 ERP 记录则复用，否则同键补写一次。"""
        with self._order_service.transaction():
            base = self._require_run_order_locked(po_id, actor)
            if not base.receipt_unknown:
                raise OrderStateError(
                    "该采购单没有待核查的回执不明写入，无需同键核查"
                )
            return self._execute_locked(po_id, actor)

    def _execute_locked(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> ErpReceipt:
        base = self._require_run_order_locked(po_id, actor)
        if base.receipt_unknown:
            with self._order_service.reconcile_write(
                po_id, actor, self._erp.lookup_by_key
            ) as existing:
                return self._write_locked(base, require_identity(actor), existing)
        if base.erp_in_flight:
            raise OrderStateError("该采购单已有在途 ERP 写入")
        return self._write_locked(base, require_identity(actor), None)

    def _write_locked(
        self, base: PurchaseOrder, identity: ControlledIdentity, existing: object
    ) -> ErpReceipt:
        po_id = base.po_id
        current_approval_id = base.approval_id
        if base.erp_receipt is not None:
            self._record_erp_ledger_locked(
                base, current_approval_id, LedgerOutcome.DUPLICATE, base.risk_level
            )
            return base.erp_receipt

        if base.status in TERMINATED_PO_STATUSES:
            raise OrderStateError(
                f"采购单状态为 {base.status.value}，已终止，禁止写入 ERP"
            )
        if base.status is PoStatus.CONFIRMED:
            raise OrderStateError("采购单已确认，禁止重复写入 ERP")
        if base.status is not PoStatus.PENDING_APPROVAL:
            raise OrderStateError(
                f"采购单状态为 {base.status.value}，禁止写入 ERP"
            )
        if (
            isinstance(base.qty, bool)
            or not isinstance(base.qty, int)
            or base.qty <= 0
        ):
            raise OrderStateError("采购数量非法（必须大于 0），禁止写入 ERP")

        approval = self._order_service.control.get_approval(current_approval_id)
        if approval.state is not ApprovalState.APPROVED:
            raise ApprovalStateError(_unapproved_message(approval.state))

        claimed_here = False
        if not base.erp_in_flight:
            base = self._order_service.claim_erp_write(po_id, identity)
            claimed_here = True

        def _writer(form: ApprovalForm) -> object:
            record = existing or self._erp.lookup_by_key(base.idempotency_key)
            if record is not None:
                return record
            return self._erp.write_order(base, form)

        try:
            if not base.revised:
                self._order_service.execute_approved(
                    po_id, identity, erp_writer=_writer
                )
            else:
                self._order_service.control.execute(
                    current_approval_id, identity, erp_writer=_writer
                )
        except ErpRejected as exc:
            receipt = ErpReceipt(
                po_id=base.po_id,
                approval_id=current_approval_id,
                status="rejected",
                message=exc.message,
                erp_result=exc.detail,
            )
            self._order_service.record_erp_rejection(receipt, identity)
            return receipt
        except ErpReceiptUnknown:
            self._order_service.mark_receipt_unknown(po_id, identity)
            self._record_erp_ledger_locked(
                base,
                current_approval_id,
                ERP_WRITE_UNKNOWN_OUTCOME,
                base.risk_level,
            )
            raise
        except Exception:
            if claimed_here:
                self._complete_if_in_flight_locked(base.po_id, identity)
            raise

        completed = self._order_service.complete_erp_write(po_id, identity)
        return completed.erp_receipt
