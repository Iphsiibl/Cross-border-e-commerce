"""创建待批采购单（T-308，FR-027、FR-023、FR-032、FR-033、FR-036）。

核心行为：
- 以已通过 FR-022 幂等校验的补货草稿（T-302 ``Draft``）创建不可撤销采购单
  （``reversibility=False``），返回 ``po_id``、``status=pending_approval``、
  ``approval_id``、``total`` 等字段。任何金额（含 FR-023 标注 ``auto`` 的
  4800 CNY 建议）都必须走审批，低额 PO 也须采购经理批准；未批准前不写 ERP。
  〔FR-027、Q-022、Q-039、ACC-014、ACC-212、ACC-213〕
- 创建时按 FR-027 路由控制面：FR-030 风险分级 → FR-031 策略判定（写出
  ``supply_route_v1.0`` 的审批链）→ FR-032 创建审批单（携带 PO 店仓范围，控制面
  绑定受控 ERP 授权表）→ FR-033 账本追加一条 ``po_create`` 记录。策略判定若因
  缺少合规审批链而拒绝则不建单、不记账。〔Q-014、Q-056、Q-074〕
- 供应商或数量与补货草稿不一致、或 ERP 对照标「待计划员复核」时，须提供
  有效计划员复核记录，否则拒绝并给出可读原因；复核后仍须审批。〔Q-037〕
- 同键重复创建返回同一 PO（优先于草稿供应商必填校验）；同键异明细按幂等冲突
  拒绝；并发同键只产生一个 PO。转 PO 后继续占用采购意图；驳回或取消仅在确认
  无有效 PO 且在途 ERP 写入为零时释放，释放后新键重提只产生一份新草稿，旧键
  重放不重建。〔Q-028、Q-053〕
- 写入 ERP 成功后采购单进入 ``confirmed`` 并记录回执；已确认、审批已执行或
  已写 ERP 的采购单一律不可取消，也不得释放采购意图。〔FR-028、FR-029〕
- 停止审计：按 ADR-0004 以运行编号保存 ``stop_reason``、有序的
  ``other_reasons`` 与经过安全检查的 ``message``，并同步在账本记一条
  ``replenishment_calc``／``stop`` 记录；停止时不产生草稿、PO 或 ERP 写入，
  已记录停止的运行不得继续创建采购单。〔FR-020、FR-033、Q-080〕

接入约束：
- 调用方必须通过 ``service.control.execute(...)`` 或
  ``service.execute_approved(...)`` 执行采购单 ERP 写入；不得直接调用未绑定
  的基类方法（如 ``ControlPlane.execute(...)``）或访问/改写私有属性。
- ERP 写入守卫与草稿释放守卫只绑定一次；已绑定到某个服务的控制面或草稿
  存储不得由第二个 ``OrderService`` 接管。
- 释放采购意图必须经 ``service.release_intent``；直接调用公开草稿存储的
  ``release_intent`` 时必须显式提供草稿编号，且仍受采购单状态守卫约束。

边界：
- 金额按 ADR-0002 用十进制精确计算，禁止从浮点构造；Q-107 约定供应链裸 int
  按主单位解释（20 即 20 CNY）。
- 查询按 FR-036 校验 READ 与店仓交集；创建、取消、释放与在途登记校验 RUN 与
  店仓交集，缺 ERP 映射即停止（``MissingErpMapping``），不换高权账号重试。
- 首版状态仅同进程内存保留（ADR-0001），重启丢失，不承诺跨重启恢复。
- T-307 已验收账本记录不含停止明细字段；本模块在自身范围按运行编号与账本
  记录号补齐只读审计明细，不改动 T-307 的公共记录结构。
"""

from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Context, Decimal, InvalidOperation
from threading import RLock

from access.scope import (
    Action,
    ControlledIdentity,
    ErpRegistry,
    PermissionDenied,
    Role,
    authorize,
    effective_stores,
)
from access.scope.identity import StoreKey, require_identity
from supply.approval import (
    ApprovalState,
    ControlPlane,
    LedgerActionType,
    LedgerOutcome,
)
from supply.dedup import Draft, DraftStore, SubmitResult
from supply.policy import (
    POLICY_RELEASE,
    POLICY_VERSION,
    ActionIntent,
    ActionType,
    PolicyOutcome,
    assess_risk,
    decide_action_policy,
)
from supply.route import decide_approval_route
from supply.stops import StopReason, StopResult, StopStatus

from .control import OrderControlPlane
from .models import (
    ACTIVE_PO_STATUSES,
    MAX_STATUS_REASON_LENGTH,
    PO_CANCEL_ACTION,
    PO_CANCELLED_OUTCOME,
    RELEASABLE_PO_STATUSES,
    TERMINATED_PO_STATUSES,
    ErpReceipt,
    IntentRelease,
    OrderError,
    OrderInputError,
    OrderStateError,
    OrderStoppedError,
    PlannerReview,
    PoCreationError,
    PoStatus,
    PurchaseOrder,
    StopAudit,
    clean_text,
    sanitize_stop_message,
)
from .store import ReleasableDraftStore

__all__ = ["OrderService"]


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OrderInputError(f"{label}必须是非空白文本")
    return value


def _parse_price(value: object) -> Decimal:
    """解析 CNY 单价：支持 Decimal、主单位整数或十进制文本，禁止浮点。"""
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise OrderInputError(
            "单价须用 Decimal、整数（主单位）或十进制文本表示，禁止浮点构造金额"
        )
    try:
        price = Decimal(value, context=Context(traps=[InvalidOperation]))
    except (InvalidOperation, ValueError, TypeError):
        raise OrderInputError("单价无法解析为十进制金额") from None
    if not price.is_finite():
        raise OrderInputError("单价不是有限数值，拒绝创建采购单")
    if price < 0:
        raise OrderInputError("单价不能为负，拒绝创建采购单")
    return price


def _require_quantity(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise OrderInputError("采购数量 quantity 必须是正整数")
    return value


def _reason_value(reason: object) -> str:
    if isinstance(reason, StopReason):
        return reason.value
    if isinstance(reason, str) and reason.strip():
        return reason
    raise OrderInputError("停止原因无效，拒绝记录停止结果")


class OrderService:
    """进程内待批采购单服务（ADR-0001、FR-027）。

    构造参数：
    - ``erp_registry``：受控 ERP 授权表；每次受保护操作按 Agent ∩ ERP 店仓
      交集校验，缺映射即停止。默认同时用它构造 ``OrderControlPlane``，满足
      Q-074「控制面绑定受控 ERP 授权表」。
    - ``control``：可选的 ``OrderControlPlane``；未传入时由本服务创建并绑定
      采购单 ERP 写入守卫。普通 ``ControlPlane`` 会被拒绝，避免绕过取消/终止
      采购单的写入拦截。
    - ``policy_version``：生效策略版本；默认 ``supply_route_v1.0``，传 ``None``
      表示未配置（写入与记账均被拒绝），用于验证 Q-007 的缺版本禁写。
    - ``drafts``：草稿存储；默认使用与 ``erp_registry`` 绑定的
      ``ReleasableDraftStore``，以便 Q-053 释放采购意图。
    - ``clock``：返回带时区时间戳的时钟，默认 UTC 当前时间。
    """

    def __init__(
        self,
        *,
        erp_registry: ErpRegistry,
        control: ControlPlane | None = None,
        policy_version: str | None = POLICY_VERSION,
        drafts: DraftStore | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(erp_registry, ErpRegistry):
            raise OrderInputError("缺少受控 ERP 授权表，无法创建采购单服务")
        self._lock = RLock()
        self._erp_registry = erp_registry
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._by_id: dict[str, PurchaseOrder] = {}
        self._by_key: dict[str, PurchaseOrder] = {}
        self._by_approval: dict[str, str] = {}
        self._next_number = 1
        self._stop_audits: dict[str, StopAudit] = {}
        self._stop_order: list[str] = []
        self._erp_writes = 0
        if control is not None:
            if not isinstance(control, OrderControlPlane):
                raise OrderInputError(
                    "采购单服务需要带 ERP 写入守卫的 OrderControlPlane；"
                    "普通控制面可能绕过取消/终止拦截，已拒绝"
                )
            control.bind_erp_write_hooks(
                guard=self._guard_approval_erp_write,
                observer=self._observe_erp_write,
                state_lock=self._lock,
            )
        else:
            control = OrderControlPlane(
                erp_registry=erp_registry,
                clock=self._clock,
                policy_version=policy_version,
                erp_write_guard=self._guard_approval_erp_write,
                erp_write_observer=self._observe_erp_write,
                state_lock=self._lock,
            )
        self._control: OrderControlPlane = control
        if drafts is None:
            drafts = ReleasableDraftStore(
                lock=self._lock,
                erp_registry=erp_registry,
                release_guard=self._guard_draft_release,
            )
        elif isinstance(drafts, ReleasableDraftStore):
            drafts.bind_release_guard(self._guard_draft_release)
        self._drafts = drafts

    # ------------------------------------------------------------------
    # 只读属性与查询
    # ------------------------------------------------------------------

    @property
    def control(self) -> ControlPlane:
        """共享审批控制面实例。"""
        return self._control

    @property
    def erp_registry(self) -> ErpRegistry:
        """受控 ERP 授权表。"""
        return self._erp_registry

    @property
    def drafts(self) -> DraftStore:
        """草稿存储实例。"""
        return self._drafts

    @property
    def erp_writes(self) -> int:
        """本服务的可观测 ERP 写入次数：仅在守卫放行且模拟写入成功后递增。"""
        with self._lock:
            return self._erp_writes

    @property
    def stop_audits(self) -> tuple[StopAudit, ...]:
        """按记录顺序返回全部停止审计明细（只读快照）。"""
        with self._lock:
            return tuple(self._stop_audits[run] for run in self._stop_order)

    def get_stop_audit(self, run_id: object) -> StopAudit | None:
        """按运行编号回读停止审计明细（ADR-0004）。"""
        if not isinstance(run_id, str) or not run_id.strip():
            return None
        with self._lock:
            return self._stop_audits.get(run_id)

    def submit_draft(
        self,
        identity: ControlledIdentity | None,
        *,
        idempotency_key: object,
        quantity: object,
        sku: object,
        observation_date: object,
        scope: object,
    ) -> SubmitResult:
        """委托草稿存储按 FR-022 去重提交（与采购单共用同一写锁）。"""
        with self._lock:
            return self._drafts.submit(
                identity,
                idempotency_key=idempotency_key,
                quantity=quantity,
                sku=sku,
                observation_date=observation_date,
                scope=scope,
            )

    def count(self, *, identity: ControlledIdentity | None) -> int:
        """统计当前身份可读的采购单数量。"""
        with self._lock:
            ident = require_identity(identity)
            allowed = self._allowed_scopes_locked(ident, Action.READ)
            return sum(order.scope in allowed for order in self._by_id.values())

    def get(
        self, po_id: object, *, identity: ControlledIdentity | None
    ) -> PurchaseOrder | None:
        """按编号查询当前身份可读的采购单。"""
        with self._lock:
            ident = require_identity(identity)
            allowed = self._allowed_scopes_locked(ident, Action.READ)
            order = self._by_id.get(po_id) if isinstance(po_id, str) else None
            if order is None or order.scope not in allowed:
                return None
            return order

    def get_by_key(
        self, idempotency_key: object, *, identity: ControlledIdentity | None
    ) -> PurchaseOrder | None:
        """按幂等键查询当前身份可读的采购单。"""
        with self._lock:
            ident = require_identity(identity)
            allowed = self._allowed_scopes_locked(ident, Action.READ)
            order = (
                self._by_key.get(idempotency_key)
                if isinstance(idempotency_key, str)
                else None
            )
            if order is None or order.scope not in allowed:
                return None
            return order

    def get_by_approval(
        self, approval_id: object, *, identity: ControlledIdentity | None
    ) -> PurchaseOrder | None:
        """按审批引用查询当前身份可读的采购单。"""
        with self._lock:
            ident = require_identity(identity)
            allowed = self._allowed_scopes_locked(ident, Action.READ)
            order = (
                self._by_id.get(self._by_approval.get(approval_id, ""))
                if isinstance(approval_id, str)
                else None
            )
            if order is None or order.scope not in allowed:
                return None
            return order

    def orders_for(
        self, identity: ControlledIdentity | None
    ) -> tuple[PurchaseOrder, ...]:
        """返回当前身份可读的采购单快照（按创建顺序）。"""
        with self._lock:
            ident = require_identity(identity)
            allowed = self._allowed_scopes_locked(ident, Action.READ)
            return tuple(
                order for order in self._by_id.values() if order.scope in allowed
            )

    # ------------------------------------------------------------------
    # 内部辅助（调用方须已持锁）
    # ------------------------------------------------------------------

    def _allowed_scopes_locked(
        self, identity: ControlledIdentity, action: Action
    ) -> frozenset[StoreKey]:
        authorize(identity, action)
        authorization = self._erp_registry.authorization_for(identity)
        return effective_stores(identity, authorization)

    def _now_locked(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise OrderError("采购单时间戳无效，须提供带时区的时间")
        return value

    def _publish_locked(self, order: PurchaseOrder) -> None:
        self._by_id[order.po_id] = order
        self._by_key[order.idempotency_key] = order
        self._by_approval[order.approval_id] = order.po_id

    def _require_order_locked(self, po_id: object) -> PurchaseOrder:
        if not isinstance(po_id, str) or not po_id.strip():
            raise OrderError("采购单编号无效，操作被拒绝")
        order = self._by_id.get(po_id)
        if order is None:
            raise OrderError("采购单不存在，操作被拒绝")
        return order

    def _authorized_order_locked(
        self,
        po_id: object,
        actor: ControlledIdentity | None,
        *,
        action: Action,
    ) -> tuple[PurchaseOrder, ControlledIdentity]:
        ident = require_identity(actor)
        allowed = self._allowed_scopes_locked(ident, action)
        order = self._require_order_locked(po_id)
        if order.scope not in allowed:
            raise PermissionDenied("没有该店仓的采购单操作权限")
        return order, ident

    def _require_erp_write_allowed_locked(self, order: PurchaseOrder) -> None:
        """已取消或已终止的采购单禁止写入 ERP（FR-033、Q-053）。

        已确认（已写入 ERP）的采购单交给 T-307 按审批已执行/幂等键已写拒绝
        重复执行，保持上游 ``ApprovalStateError`` 语义。
        """
        if order.receipt_unknown:
            raise OrderStateError("回执不明，须先按同键核查")
        if order.status in TERMINATED_PO_STATUSES:
            raise OrderStateError(
                f"采购单状态为 {order.status.value}，已终止，禁止写入 ERP"
            )
        if order.status is PoStatus.CONFIRMED:
            return
        if order.status is not PoStatus.PENDING_APPROVAL:
            raise OrderStateError(
                f"采购单状态为 {order.status.value}，禁止写入 ERP"
            )

    def _is_erp_committed_locked(self, order: PurchaseOrder) -> bool:
        """判断采购单是否已执行审批或已写入 ERP（不可取消、禁止释放意图）。"""
        if order.erp_receipt is not None or order.status is PoStatus.CONFIRMED:
            return True
        approval = self._control.get_approval(order.approval_id)
        return approval.state is ApprovalState.EXECUTED

    def _guard_draft_release(
        self,
        *,
        sku: object,
        observation_date: object,
        scope: object,
        draft_id: object,
    ) -> None:
        """草稿存储释放守卫：存在有效/已写 ERP 采购单或在途写入时拒绝释放。"""
        with self._lock:
            intent_key = (sku, observation_date, scope)
            for order in self._by_id.values():
                if (
                    order.sku_key,
                    order.observation_date,
                    order.scope,
                ) != intent_key:
                    continue
                if self._is_erp_committed_locked(order):
                    raise OrderStateError(
                        f"采购单 {order.po_id} 已执行审批或已写入 ERP，"
                        "禁止释放采购意图"
                    )
                if order.erp_in_flight:
                    raise OrderStateError("仍有在途 ERP 写入，禁止释放采购意图")
                if order.status in ACTIVE_PO_STATUSES:
                    raise OrderStateError(
                        f"仍有有效采购单 {order.po_id}，禁止释放采购意图"
                    )

    def _guard_approval_erp_write(self, approval_id: str) -> None:
        """控制面 execute 前置守卫：拦截关联已终止采购单的 ERP 写入。"""
        with self._lock:
            order = (
                self._by_id.get(self._by_approval.get(approval_id, ""))
                if isinstance(approval_id, str)
                else None
            )
            if order is None:
                # 独立演练或非采购单审批：保持 T-307 原有行为。
                return
            if order.approval_id != approval_id:
                raise OrderStateError("历史审批已失效，禁止写入 ERP")
            self._require_erp_write_allowed_locked(order)

    def _observe_erp_write(
        self, approval_id: str, receipt_result: object = None
    ) -> None:
        """模拟 ERP 写入成功后递增可观测计数并落 confirmed 状态与回执。"""
        with self._lock:
            order = (
                self._by_id.get(self._by_approval.get(approval_id, ""))
                if isinstance(approval_id, str)
                else None
            )
            if order is None:
                return
            if order.erp_receipt is not None or order.status is PoStatus.CONFIRMED:
                return
            self._erp_writes += 1
            updated = replace(
                order,
                status=PoStatus.CONFIRMED,
                erp_receipt=ErpReceipt(
                    po_id=order.po_id,
                    approval_id=approval_id,
                    status="confirmed",
                    message="模拟 ERP 写入成功",
                    erp_result=receipt_result,
                ),
            )
            self._publish_locked(updated)

    def _validate_review_locked(
        self,
        review: PlannerReview,
        draft: Draft,
        *,
        supplier_mismatch: bool,
        qty_mismatch: bool,
        erp_review_required: bool,
        supplier_id: str,
        qty: int,
    ) -> None:
        reviewer = require_identity(review.reviewed_by)
        if reviewer.role is not Role.PLANNER:
            raise PermissionDenied("复核人须为计划员，操作被拒绝")
        authorize(reviewer, Action.RUN)
        authorization = self._erp_registry.authorization_for(reviewer)
        if draft.scope not in effective_stores(reviewer, authorization):
            raise PermissionDenied("复核人无该店仓授权，操作被拒绝")
        if supplier_mismatch and review.supplier_id != supplier_id:
            raise PoCreationError(
                "复核记录中的供应商与本次请求不一致，复核无效，拒绝创建采购单"
            )
        if qty_mismatch and review.quantity != qty:
            raise PoCreationError(
                "复核记录中的数量与本次请求不一致，复核无效，拒绝创建采购单"
            )
        if erp_review_required and not review.erp_reviewed:
            raise PoCreationError("ERP 对照复核记录未确认，拒绝创建采购单")

    # ------------------------------------------------------------------
    # FR-027 创建待批采购单
    # ------------------------------------------------------------------

    def create_po(
        self,
        draft: object,
        actor: ControlledIdentity | None,
        *,
        supplier_id: object,
        unit_price: object,
        draft_supplier_id: object = None,
        quantity: object = None,
        review: PlannerReview | None = None,
        erp_comparison: object = None,
        approvers: Sequence[ControlledIdentity] = (),
        run_id: object = None,
    ) -> PurchaseOrder:
        """以已通过幂等校验的草稿创建待批采购单并进入控制面。

        - ``draft``：T-302 草稿存储中已存在的草稿快照（伪造或已删除即拒绝）。
        - ``supplier_id`` / ``unit_price``：本次采购供应商与 CNY 单价。
        - ``draft_supplier_id``：补货草稿/建议上的供应商，首次建单必须明确
          提供；缺失或空白按无法确定草稿供应商拒绝并给出可读原因，不静默跳过
          一致性校验。同键已存在采购单时优先返回原采购单，不因缺少该参数报错；
          与 ``supplier_id`` 不一致须提供 ``review``。
        - ``quantity``：覆盖草稿数量的请求值；与草稿不一致须提供 ``review``。
        - ``review``：计划员复核记录，必须由有店仓权限的计划员作出且与请求值
          一致；复核后仍按 FR-027 审批。
        - ``erp_comparison``：T-305 ERP 对照结果；``review_required=True`` 时
          须 ``review.erp_reviewed`` 确认，否则暂停转单（Q-037）。
        - ``approvers``：可选审批人池；提供时按 FR-031 校验能否组成合规审批链。
        - ``run_id``：可选补货运行编号；该运行已记录停止时拒绝创建。
        """
        with self._lock:
            identity = require_identity(actor)
            authorize(identity, Action.RUN)
            if not isinstance(draft, Draft):
                raise OrderInputError("须提供已通过幂等校验的补货草稿，拒绝创建采购单")
            key = draft.idempotency_key
            if not isinstance(key, str) or not key.strip():
                raise OrderInputError("草稿缺少幂等键，拒绝创建采购单")
            supplier = _require_text(supplier_id, "供应商 supplier_id")
            price = _parse_price(unit_price)
            if (
                isinstance(draft.quantity, bool)
                or not isinstance(draft.quantity, int)
                or draft.quantity <= 0
            ):
                raise OrderInputError("草稿数量无效，拒绝创建采购单")
            qty = draft.quantity if quantity is None else _require_quantity(quantity)
            if review is not None and not isinstance(review, PlannerReview):
                raise OrderInputError("复核记录无效，须为 PlannerReview")
            run = None if run_id is None else _require_text(run_id, "运行编号 run_id")
            erp_review_required = False
            if erp_comparison is not None:
                flag = getattr(erp_comparison, "review_required", None)
                if not isinstance(flag, bool):
                    raise OrderInputError(
                        "ERP 对照结果无效，缺少 review_required 标记"
                    )
                erp_review_required = flag
            if approvers is None or isinstance(approvers, (str, bytes)) or not isinstance(
                approvers, Sequence
            ):
                raise OrderInputError("审批人池无效，须为受控身份序列")
            approver_pool = tuple(approvers)

            allowed = self._allowed_scopes_locked(identity, Action.RUN)
            if draft.scope not in allowed:
                raise PermissionDenied("没有该店仓的采购单操作权限")

            stored = self._drafts.get(draft.draft_id, identity=identity)
            if stored is None or stored != draft:
                raise PoCreationError(
                    "草稿不存在或与已通过幂等校验的草稿不一致，拒绝创建采购单"
                )

            if run is not None and run in self._stop_audits:
                audit = self._stop_audits[run]
                raise OrderStoppedError(
                    f"补货运行已停止，禁止创建采购单：{audit.message}"
                )

            existing = self._by_key.get(key)
            if existing is not None:
                if existing.scope not in allowed:
                    raise PermissionDenied("没有该店仓的采购单操作权限")
                total = price * qty
                same = (
                    existing.draft_id == draft.draft_id
                    and existing.sku_key == draft.sku
                    and existing.observation_date == draft.observation_date
                    and existing.scope == draft.scope
                    and existing.supplier_id == supplier
                    and existing.qty == qty
                    and existing.unit_price == price
                    and existing.total == total
                )
                if not same:
                    raise PoCreationError(
                        f"同一幂等键已存在采购单 {existing.po_id}，"
                        "但采购单明细与本次请求不一致，拒绝创建（idempotency_conflict）"
                    )
                return existing

            # 草稿供应商必须明确：无法确定时不静默放行，直接拒绝并可读说明。
            # 放在幂等重放之后，保证同键已建单时优先返回原采购单（ACC-014）。
            if not isinstance(draft_supplier_id, str) or not draft_supplier_id.strip():
                raise PoCreationError(
                    "缺少或无法确定补货草稿供应商（draft_supplier_id），"
                    "无法校验供应商一致性，拒绝创建采购单"
                )
            expected_supplier = draft_supplier_id

            supplier_mismatch = supplier != expected_supplier
            qty_mismatch = quantity is not None and qty != draft.quantity
            if review is not None:
                self._validate_review_locked(
                    review,
                    draft,
                    supplier_mismatch=supplier_mismatch,
                    qty_mismatch=qty_mismatch,
                    erp_review_required=erp_review_required,
                    supplier_id=supplier,
                    qty=qty,
                )
            elif supplier_mismatch:
                raise PoCreationError(
                    "供应商与补货草稿不一致且无计划员复核记录，拒绝创建采购单"
                )
            elif qty_mismatch:
                raise PoCreationError(
                    "采购数量与补货草稿不一致且无计划员复核记录，拒绝创建采购单"
                )
            elif erp_review_required:
                raise PoCreationError(
                    "ERP 建议量与补货草稿对照待计划员复核，未复核不得转采购单，拒绝创建"
                )

            total = price * qty
            route_decision = decide_approval_route(total)
            if route_decision is None:
                raise PoCreationError("货值无效，无法标注建议路由，拒绝创建采购单")
            assessment = assess_risk(total, ActionType.WRITE)
            if assessment.stopped or assessment.risk_level is None:
                raise PoCreationError(
                    assessment.stop_reason or "金额无法完成风险分级，拒绝创建采购单"
                )
            risk_level = assessment.risk_level
            outcome, chain = POLICY_RELEASE.write_approvals[risk_level]
            if outcome not in (PolicyOutcome.APPROVAL, PolicyOutcome.MULTI_APPROVAL):
                raise PoCreationError("策略判定非审批路径，拒绝创建采购单")

            if approver_pool:
                intent = ActionIntent(
                    ActionType.WRITE,
                    total,
                    reversibility=False,
                    idempotency_key=key,
                )
                decision = decide_action_policy(
                    intent, initiator=identity, approvers=approver_pool
                )
                if decision.stopped:
                    reason = decision.stop_reason or "策略判定停止"
                    raise PoCreationError(f"策略判定停止：{reason}，拒绝创建采购单")
                if decision.outcome is not outcome or decision.outcome not in (
                    PolicyOutcome.APPROVAL,
                    PolicyOutcome.MULTI_APPROVAL,
                ):
                    reason = decision.reason or "策略拒绝"
                    raise PoCreationError(f"策略判定拒绝创建采购单：{reason}")
                if decision.risk_level is not None:
                    risk_level = decision.risk_level

            now = self._now_locked()
            po_id = f"PO-{now.year:04d}-{self._next_number:04d}"
            approval = self._control.create_approval(
                initiator=identity,
                required_nodes=chain,
                scope=draft.scope,
                object_ref=po_id,
                idempotency_key=key,
                risk_level=risk_level,
            )
            record = self._control.record_action(
                LedgerActionType.PO_CREATE,
                object_ref=po_id,
                outcome=LedgerOutcome.SUCCESS,
                risk_level=risk_level,
                approval_id=approval.approval_id,
                idempotency_key=key,
            )
            order = PurchaseOrder(
                po_id=po_id,
                draft_id=draft.draft_id,
                sku_key=draft.sku,
                supplier_id=supplier,
                qty=qty,
                unit_price=price,
                total=total,
                idempotency_key=key,
                status=PoStatus.PENDING_APPROVAL,
                approval_id=approval.approval_id,
                scope=draft.scope,
                observation_date=draft.observation_date,
                risk_level=risk_level,
                policy_version=POLICY_VERSION,
                suggestion_route=route_decision.route.value,
                required_approvers=approval.required_approvers,
                reversibility=False,
                created_at=record.created_at,
            )
            self._next_number += 1
            self._publish_locked(order)
            return order

    # ------------------------------------------------------------------
    # 审批结果、取消、在途 ERP 写入与采购意图释放（Q-053）
    # ------------------------------------------------------------------

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """与受控执行入口共用临界区，直到回执及账本发布完毕。"""
        with self._lock:
            yield

    def revise_quantity(
        self, po_id: object, actor: ControlledIdentity | None, *, quantity: object
    ) -> PurchaseOrder:
        with self._lock:
            base, identity = self._authorized_order_locked(po_id, actor, action=Action.RUN)
            if base.status is not PoStatus.PENDING_APPROVAL:
                raise OrderStateError(f"采购单状态为 {base.status.value}，不能修改数量")
            if base.erp_in_flight:
                raise OrderStateError("存在在途或回执不明的 ERP 写入，禁止修改采购单")
            if (
                isinstance(quantity, bool)
                or not isinstance(quantity, int)
                or quantity <= 0
            ):
                raise OrderInputError("采购数量 quantity 必须是正整数")
            current_approval_id = base.approval_id
            current_approval = self._control.get_approval(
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

            new_approval = self._control.create_approval(
                initiator=identity,
                required_nodes=chain,
                scope=base.scope,
                object_ref=base.po_id,
                idempotency_key=base.idempotency_key,
                risk_level=risk_level,
            )
            self._control.record_action(
                "po_modify",
                object_ref=base.po_id,
                outcome="modified",
                risk_level=risk_level,
                approval_id=new_approval.approval_id,
                idempotency_key=base.idempotency_key,
            )
            updated = replace(
                base, approval_id=new_approval.approval_id, qty=quantity,
                total=total, risk_level=risk_level, revised=True,
                required_approvers=new_approval.required_approvers,
                suggestion_route=route_decision.route.value,
            )
            self._publish_locked(updated)
            return updated

    def mark_receipt_unknown(self, po_id: object, actor: ControlledIdentity | None) -> None:
        with self._lock:
            order, _ = self._authorized_order_locked(po_id, actor, action=Action.RUN)
            if not order.erp_in_flight or order.status is not PoStatus.PENDING_APPROVAL:
                raise OrderStateError("该采购单没有待核查写入")
            self._publish_locked(replace(order, receipt_unknown=True))

    @contextmanager
    def reconcile_write(
        self, po_id: object, actor: ControlledIdentity | None,
        lookup: Callable[[str], object],
    ) -> Iterator[object]:
        """核查同键后仅在锁内允许恢复执行，未得终态则恢复待核查标记。"""
        with self._lock:
            order, _ = self._authorized_order_locked(po_id, actor, action=Action.RUN)
            if not order.receipt_unknown:
                raise OrderStateError("该采购单没有待核查写入")
            existing = lookup(order.idempotency_key)
            self._publish_locked(replace(order, receipt_unknown=False))
            try:
                yield existing
            finally:
                if self._by_id[order.po_id].erp_receipt is None:
                    self._publish_locked(order)

    def record_erp_rejection(
        self, receipt: ErpReceipt, actor: ControlledIdentity | None
    ) -> None:
        with self._lock:
            order, _ = self._authorized_order_locked(receipt.po_id, actor, action=Action.RUN)
            if (
                order.status is not PoStatus.PENDING_APPROVAL
                or order.receipt_unknown
                or not order.erp_in_flight
                or order.approval_id != receipt.approval_id
                or receipt.status != "rejected"
                or self._control.get_approval(order.approval_id).state is not ApprovalState.APPROVED
            ):
                raise OrderStateError("拒绝回执与在途采购单不匹配")
            self._control.record_action(
                LedgerActionType.ERP_WRITE, object_ref=order.po_id,
                outcome=LedgerOutcome.REJECTED, risk_level=order.risk_level,
                approval_id=order.approval_id, idempotency_key=order.idempotency_key,
            )
            self._publish_locked(replace(
                order, status=PoStatus.FAILED, erp_receipt=receipt, erp_in_flight=False,
            ))

    def reject_po(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> PurchaseOrder:
        """按审批节点授权驳回采购单，并在条件满足时释放采购意图。"""
        with self._lock:
            ident = require_identity(actor)
            allowed = self._allowed_scopes_locked(ident, Action.READ)
            order = self._require_order_locked(po_id)
            if order.scope not in allowed:
                raise PermissionDenied("没有该店仓的采购单操作权限")
            if order.receipt_unknown:
                raise OrderStateError("回执不明，须先按同键核查")
            if order.status is not PoStatus.PENDING_APPROVAL:
                raise OrderStateError(
                    f"采购单状态为 {order.status.value}，不能再次驳回"
                )
            self._control.reject(order.approval_id, actor)
            updated = replace(order, status=PoStatus.REJECTED)
            self._publish_locked(updated)
            self._try_release_locked(updated)
            return self._by_id[updated.po_id]

    def cancel_po(
        self,
        po_id: object,
        actor: ControlledIdentity | None,
        *,
        reason: object = None,
    ) -> PurchaseOrder:
        """取消待批采购单；确认无有效 PO 且在途写入后才能释放意图。"""
        with self._lock:
            ident = require_identity(actor)
            allowed = self._allowed_scopes_locked(ident, Action.RUN)
            order = self._require_order_locked(po_id)
            if order.scope not in allowed:
                raise PermissionDenied("没有该店仓的采购单操作权限")
            if order.receipt_unknown:
                raise OrderStateError("回执不明，须先按同键核查")
            if self._is_erp_committed_locked(order):
                raise OrderStateError(
                    "采购单已执行审批或已写入 ERP，不能取消"
                )
            if order.status is not PoStatus.PENDING_APPROVAL:
                raise OrderStateError(
                    f"采购单状态为 {order.status.value}，不能取消"
                )
            clean_reason = (
                None
                if reason is None
                else clean_text(
                    reason, "取消原因", max_length=MAX_STATUS_REASON_LENGTH
                )
            )
            updated = replace(
                order,
                status=PoStatus.CANCELLED,
                status_reason=clean_reason,
            )
            # 取消动作必须留痕（FR-033）：先追加账本再发布状态，拒绝时不改状态。
            self._control.record_action(
                PO_CANCEL_ACTION,
                object_ref=updated.po_id,
                outcome=PO_CANCELLED_OUTCOME,
                risk_level=updated.risk_level,
                approval_id=updated.approval_id,
                idempotency_key=updated.idempotency_key,
            )
            self._publish_locked(updated)
            self._try_release_locked(updated)
            return self._by_id[updated.po_id]

    def claim_erp_write(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> PurchaseOrder:
        """登记在途 ERP 写入（供 T-309 执行接入与 Q-053 释放判断）。"""
        with self._lock:
            order, _ = self._authorized_order_locked(
                po_id, actor, action=Action.RUN
            )
            self._require_erp_write_allowed_locked(order)
            approval = self._control.get_approval(order.approval_id)
            if approval.state is not ApprovalState.APPROVED:
                raise OrderStateError("未批准不得发起 ERP 写入，操作被拒绝")
            if order.erp_in_flight:
                raise OrderStateError("该采购单已有在途 ERP 写入，禁止重复发起")
            updated = replace(order, erp_in_flight=True)
            self._publish_locked(updated)
            return updated

    def execute_approved(
        self,
        po_id: object,
        actor: ControlledIdentity | None,
        *,
        erp_writer: Callable[[object], object],
    ):
        """经守卫执行获批采购单的模拟 ERP 写入（T-308 自有写入路径）。

        委托带守卫的控制面执行：已取消/驳回/失败的采购单在控制面校验前被拒绝，
        不调用模拟 ERP 回调、不追加账本记录、不更改审批状态。
        """
        with self._lock:
            order = self._require_order_locked(po_id)
            self._require_erp_write_allowed_locked(order)
            return self._control.execute(
                order.approval_id, actor, erp_writer=erp_writer
            )

    def complete_erp_write(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> PurchaseOrder:
        """结束在途 ERP 写入登记（不改变审批或 ERP 记录结果）。"""
        with self._lock:
            order, _ = self._authorized_order_locked(
                po_id, actor, action=Action.RUN
            )
            if order.receipt_unknown:
                raise OrderStateError("回执不明，须先按同键核查")
            if not order.erp_in_flight:
                raise OrderStateError("该采购单没有在途 ERP 写入，操作被拒绝")
            updated = replace(order, erp_in_flight=False)
            self._publish_locked(updated)
            return updated

    def release_intent(
        self, po_id: object, actor: ControlledIdentity | None
    ) -> IntentRelease:
        """在驳回或取消后按 Q-053 条件释放采购意图。"""
        with self._lock:
            order, _ = self._authorized_order_locked(
                po_id, actor, action=Action.RUN
            )
            return self._try_release_locked(order)

    def _try_release_locked(self, order: PurchaseOrder) -> IntentRelease:
        if self._is_erp_committed_locked(order):
            return IntentRelease(
                False, "采购单已执行审批或已写入 ERP，禁止释放采购意图"
            )
        if order.status not in RELEASABLE_PO_STATUSES:
            return IntentRelease(
                False,
                f"采购单状态为 {order.status.value}，仍为有效采购单，"
                "未释放采购意图",
            )
        intent_key = (order.sku_key, order.observation_date, order.scope)
        for other in self._by_id.values():
            if (other.sku_key, other.observation_date, other.scope) != intent_key:
                continue
            if self._is_erp_committed_locked(other):
                return IntentRelease(
                    False,
                    f"采购单 {other.po_id} 已执行审批或已写入 ERP，"
                    "禁止释放采购意图",
                )
            if other.erp_in_flight:
                return IntentRelease(
                    False, "仍有在途 ERP 写入，暂不释放采购意图"
                )
            if other.status in ACTIVE_PO_STATUSES:
                return IntentRelease(
                    False,
                    f"仍有有效采购单 {other.po_id}，暂不释放采购意图",
                )
        # 采购单侧记录已释放：重复或过时调用不得再触碰草稿意图索引。
        if order.intent_released:
            return IntentRelease(False, "采购意图已释放，重复调用无副作用")
        release = getattr(self._drafts, "release_intent", None)
        if not callable(release):
            return IntentRelease(False, "当前草稿存储不支持释放采购意图")
        # 仅释放本采购单对应草稿的意图占用，避免误删后来新草稿的占用。
        released_draft = release(
            sku=order.sku_key,
            observation_date=order.observation_date,
            scope=order.scope,
            draft_id=order.draft_id,
        )
        if released_draft is None:
            return IntentRelease(
                False, "采购意图未被本采购单草稿占用或已释放"
            )
        updated = replace(order, intent_released=True)
        self._publish_locked(updated)
        return IntentRelease(
            True,
            f"已释放采购意图（草稿 {released_draft.draft_id}）",
            released_draft,
        )

    # ------------------------------------------------------------------
    # ADR-0004 停止审计
    # ------------------------------------------------------------------

    def record_replenishment_stop(
        self,
        run_id: object,
        stop_result: object,
        *,
        idempotency_key: object = None,
    ) -> StopAudit:
        """记录补货停止结果并写入账本；停止时不产生草稿、PO 或 ERP 写入。"""
        with self._lock:
            run = _require_text(run_id, "运行编号 run_id")
            if not isinstance(stop_result, StopResult):
                raise OrderInputError(
                    "停止结果无效，须为补货停止结果 StopResult"
                )
            if (
                stop_result.status is not StopStatus.STOPPED
                or stop_result.stop_reason is None
            ):
                raise OrderInputError("补货未停止，不能记录停止结果")
            primary = _reason_value(stop_result.stop_reason)
            others: list[str] = []
            for reason in stop_result.other_reasons:
                value = _reason_value(reason)
                if value != primary and value not in others:
                    others.append(value)
            message = sanitize_stop_message(stop_result.message)
            existing = self._stop_audits.get(run)
            if existing is not None:
                same = (
                    existing.stop_reason == primary
                    and existing.other_reasons == tuple(others)
                    and existing.message == message
                )
                if same:
                    return existing
                raise OrderInputError(
                    "同一运行编号的停止记录内容不一致，拒绝覆盖"
                )
            key = (
                None
                if idempotency_key is None
                else _require_text(idempotency_key, "幂等键")
            )
            record = self._control.record_action(
                LedgerActionType.REPLENISHMENT_CALC,
                object_ref=run,
                outcome=LedgerOutcome.STOP,
                idempotency_key=key,
            )
            audit = StopAudit(
                run_id=run,
                stop_reason=primary,
                other_reasons=tuple(others),
                message=message,
                approval_id=None,
                ledger_record_id=record.record_id,
                created_at=record.created_at,
            )
            self._stop_audits[run] = audit
            self._stop_order.append(run)
            return audit
