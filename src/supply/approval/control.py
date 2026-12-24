"""单一进程内的审批控制面与只追加动作账本（T-307，FR-032、FR-033）。

设计要点（ADR-0001、Q-007、Q-014、Q-027、Q-054）：

- 审批状态机：DRAFT → PENDING → APPROVED → EXECUTED，任一非终态环节可
  REJECTED；REJECTED 与 EXECUTED 为终态，修改后须新建审批单。
- 非法迁移、越权审批节点、发起人自审或节点人员不互异均抛可读异常，状态不变
  且不调用模拟 ERP 写入，也不追加账本迁移记录。
- 多审按链顺序串行；任一驳回即停。
- 账本只追加、记录不可变；每次审批迁移与受控动作均留痕。缺生效策略版本、
  未在发布清单登记或清单未同时登记阈值与审批矩阵时禁止写入，且不产生记录。
- 审批单、账本与序号共用一个不可重入/可重入都安全的短时写锁；锁内完成校验、
  构造新快照与追加记录后原子发布，保证并发批准只生效一次。
- 首版仅同进程内存保留，读取接口提示重启失效（Q-027）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from threading import RLock
from uuid import uuid4

from access.scope import (
    Action,
    ControlledIdentity,
    ErpRegistry,
    effective_stores,
    require_erp_interface,
    PermissionDenied,
    authorize,
)
from access.scope.identity import StoreKey, freeze_grants, require_identity
from supply.policy import (
    POLICY_VERSION,
    ActionType,
    ApprovalNode,
    PolicyDecision,
    PolicyRelease,
    ActionIntent,
    RiskLevel,
)

from .models import (
    LEDGER_RESTART_NOTICE,
    ApprovalError,
    ApprovalForm,
    ApprovalState,
    ApprovalStateError,
    ApprovedStep,
    LedgerActionType,
    LedgerOutcome,
    LedgerRecord,
    PolicyVersionError,
)
from .release import DEFAULT_RELEASE_MANIFEST, require_registered_release

__all__ = ["ControlPlane"]


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ApprovalError(f"{label}无效，操作被拒绝")
    return value


def _optional_text(value: object, label: str) -> str | None:
    if value is None:
        return None
    return _text(value, label)


def _normalize_action_type(value: object) -> str:
    if isinstance(value, LedgerActionType):
        return value.value
    if isinstance(value, str) and value.strip():
        return value
    raise ApprovalError("动作类型无效，操作被拒绝")


def _action_label(action_type: str) -> str:
    try:
        return LedgerActionType(action_type).label
    except ValueError:
        return "动作"


def _normalize_outcome(value: object) -> str:
    if isinstance(value, LedgerOutcome):
        return value.value
    if isinstance(value, str) and value.strip():
        return value
    raise ApprovalError("动作结果无效，操作被拒绝")


def _normalize_risk_level(value: object) -> RiskLevel | None:
    if value is None:
        return None
    if isinstance(value, RiskLevel):
        return value
    if isinstance(value, str):
        try:
            return RiskLevel(value)
        except ValueError:
            pass
    raise ApprovalError("风险等级非法，操作被拒绝")


def _normalize_nodes(nodes: object) -> tuple[ApprovalNode, ...]:
    if isinstance(nodes, (str, bytes)) or not isinstance(nodes, Sequence):
        raise ApprovalError("审批节点序列无效，操作被拒绝")
    if not nodes:
        raise ApprovalError("审批链不能为空，须至少包含一个审批节点")
    normalized: list[ApprovalNode] = []
    for node in nodes:
        if isinstance(node, ApprovalNode):
            normalized.append(node)
        elif isinstance(node, str):
            try:
                normalized.append(ApprovalNode(node))
            except ValueError:
                raise ApprovalError(
                    "审批节点非法，须为采购经理、财务或负责人"
                ) from None
        else:
            raise ApprovalError("审批节点非法，须为采购经理、财务或负责人")
    if len(set(normalized)) != len(normalized):
        raise ApprovalError("审批节点不得重复，操作被拒绝")
    return tuple(normalized)


def _submit_state_error(state: ApprovalState) -> str:
    if state is ApprovalState.PENDING:
        return "审批单已提交，当前状态 PENDING，不能重复提交"
    return f"审批单状态为 {state.value}，不能提交"


def _approve_state_error(state: ApprovalState) -> str:
    if state is ApprovalState.DRAFT:
        return "审批单尚未提交，当前状态为 DRAFT，不能跳过提交直接批准"
    if state is ApprovalState.APPROVED:
        return "审批单已批准，不能重复批准（当前状态 APPROVED）"
    if state is ApprovalState.REJECTED:
        return "审批单已驳回且为终态，须新建审批单，不能批准（当前状态 REJECTED）"
    if state is ApprovalState.EXECUTED:
        return "审批单已执行，不能批准（当前状态 EXECUTED）"
    return f"审批单当前状态为 {state.value}，不能批准"


def _reject_state_error(state: ApprovalState) -> str:
    if state is ApprovalState.REJECTED:
        return "审批单已驳回且为终态，须新建审批单，不能再次驳回（当前状态 REJECTED）"
    if state is ApprovalState.EXECUTED:
        return "审批单已执行，不能驳回（当前状态 EXECUTED）"
    return f"审批单当前状态为 {state.value}，不能驳回"


def _execute_state_error(state: ApprovalState) -> str:
    if state in (ApprovalState.DRAFT, ApprovalState.PENDING):
        return (
            f"未批准即执行被拒绝：审批单状态为 {state.value}，禁止跳步执行"
        )
    if state is ApprovalState.REJECTED:
        return "审批单已驳回且为终态，须新建审批单，不能执行（当前状态 REJECTED）"
    if state is ApprovalState.EXECUTED:
        return "审批单已执行，不能重复执行（当前状态 EXECUTED）"
    return f"审批单当前状态为 {state.value}，不能执行"


class ControlPlane:
    """审批状态机与只追加动作账本的受控内存实例（ADR-0001）。

    构造参数：
    - ``policy_version``：生效的不可变策略版本号；``None`` 或空白表示未配置，
      所有写入被拒绝。默认使用 T-306 发布的 ``supply_route_v1.0``。
    - ``releases``：策略发布清单（版本 → ``PolicyRelease``）。默认登记
      ``POLICY_RELEASE``；传入空映射或缺少阈值／审批矩阵的清单时禁止写入。
    - ``clock``：返回带时区时间戳的时钟，默认 UTC 当前时间；用于确定性测试。
    """

    def __init__(
        self,
        *,
        policy_version: str | None = POLICY_VERSION,
        releases: Mapping[str, object] | None = None,
        clock: Callable[[], datetime] | None = None,
        erp_registry: ErpRegistry | None = None,
    ) -> None:
        self._policy_version = policy_version
        self._erp_registry = erp_registry
        if releases is None:
            source = DEFAULT_RELEASE_MANIFEST
        elif isinstance(releases, Mapping):
            source = releases
        else:
            source = {}
        self._releases: Mapping[str, object] = dict(source)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = RLock()
        self._approvals: dict[str, ApprovalForm] = {}
        self._publishing = False
        self._written_keys: set[str] = set()
        self._records: list[LedgerRecord] = []
        self._next_record_id = 1

    # ------------------------------------------------------------------
    # 只读属性与查询
    # ------------------------------------------------------------------

    @property
    def policy_version(self) -> str | None:
        """配置的生效策略版本号（未配置时为 None）。"""
        return self._policy_version

    @property
    def restart_notice(self) -> str:
        """Q-027：同进程内存账本的缓存范围提示。"""
        return LEDGER_RESTART_NOTICE

    @property
    def records(self) -> tuple[LedgerRecord, ...]:
        """按追加顺序返回全部账本记录（只读快照）。"""
        with self._lock:
            return tuple(self._records)

    def records_for(self, idempotency_key: object) -> tuple[LedgerRecord, ...]:
        """按幂等键回溯账本记录；空键或未知键返回空元组。"""
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            return ()
        with self._lock:
            return tuple(
                record
                for record in self._records
                if record.idempotency_key == idempotency_key
            )

    def records_for_approval(self, approval_id: object) -> tuple[LedgerRecord, ...]:
        """按审批引用回溯账本记录；空引用或未知引用返回空元组。"""
        if not isinstance(approval_id, str) or not approval_id.strip():
            return ()
        with self._lock:
            return tuple(
                record for record in self._records if record.approval_id == approval_id
            )

    def get_approval(self, approval_id: object) -> ApprovalForm:
        """读取审批单不可变快照；不存在时抛可读异常。"""
        with self._lock:
            return self._get_approval_locked(approval_id)

    # ------------------------------------------------------------------
    # 内部校验与账本追加（全部在锁内调用）
    # ------------------------------------------------------------------

    def _require_policy_locked(self, action_label: str) -> str:
        if self._publishing:
            raise ApprovalStateError("记账或模拟 ERP 写入期间禁止重入控制面修改状态")
        return require_registered_release(
            self._policy_version,
            self._releases,
            action_label=action_label,
        )

    def _get_approval_locked(self, approval_id: object) -> ApprovalForm:
        if not isinstance(approval_id, str) or not approval_id.strip():
            raise ApprovalError("审批单不存在或编号无效，操作被拒绝")
        form = self._approvals.get(approval_id)
        if form is None:
            raise ApprovalError("审批单不存在，操作被拒绝")
        return form

    def _optional_approval_ref_locked(
        self, approval_id: object, key: str | None, object_ref: str | None = None
    ) -> str | None:
        if approval_id is None:
            return None
        ref = _text(approval_id, "审批引用")
        if ref not in self._approvals:
            raise ApprovalError("审批引用对应的审批单不存在，操作被拒绝")
        form = self._approvals[ref]
        if key != form.idempotency_key or (object_ref is not None and object_ref != form.object_ref):
            raise ApprovalError("动作幂等键或采购对象与审批单不一致")
        return ref

    def _append_record_locked(
        self,
        *,
        action_type: str,
        object_ref: str,
        risk_level: RiskLevel | None,
        outcome: str,
        approval_id: str | None,
        idempotency_key: str | None,
        policy_version: str,
        before_publish: Callable[[], object] | None = None,
    ) -> LedgerRecord:
        # 时钟和模拟写入均为外部回调，RLock 本身不能阻止同一线程重入。
        self._publishing = True
        try:
            created_at = self._clock()
            if not isinstance(created_at, datetime) or created_at.utcoffset() is None:
                raise ApprovalError("账本时间戳无效，须提供带时区的时间")
            if self._records and created_at < self._records[-1].created_at:
                raise ApprovalError("账本时间早于上一条记录，操作被拒绝")
            record = LedgerRecord(
                record_id=f"L{self._next_record_id}",
                action_type=action_type,
                object_ref=object_ref,
                risk_level=risk_level,
                outcome=outcome,
                approval_id=approval_id,
                idempotency_key=idempotency_key,
                policy_version=policy_version,
                created_at=created_at,
            )
            if before_publish is not None:
                before_publish()
        finally:
            self._publishing = False
        self._records.append(record)
        self._next_record_id += 1
        return record

    # ------------------------------------------------------------------
    # 审批单创建与状态迁移
    # ------------------------------------------------------------------

    def create_approval(
        self,
        *,
        initiator: ControlledIdentity,
        required_nodes: Sequence[ApprovalNode | str],
        scope: StoreKey | None = None,
        object_ref: str,
        idempotency_key: str | None = None,
        risk_level: RiskLevel | str | None = None,
    ) -> ApprovalForm:
        """采购单须提供风险等级、与发布矩阵一致的节点及幂等键。无店仓时仅作演练。"""
        with self._lock:
            version = self._require_policy_locked("审批单创建")
            identity = require_identity(initiator)
            authorize(identity, Action.RUN)
            if scope is not None:
                freeze_grants((scope,), allow_pairs=True)
                if scope not in identity.stores:
                    raise PermissionDenied("发起人无该店仓授权")
            ref = _text(object_ref, "对象引用")
            key = _optional_text(idempotency_key, "幂等键")
            risk = _normalize_risk_level(risk_level)
            nodes = _normalize_nodes(required_nodes)

            if scope is not None:
                release = self._releases[version]
                assert isinstance(release, PolicyRelease)  # 已经发布清单校验
                if risk is None or nodes != release.write_approvals[risk][1]:
                    raise ApprovalError("采购审批链须与生效策略的风险等级一致")
                if key is None:
                    raise ApprovalError("采购单缺少幂等键")
            approval_id = f"A-{uuid4().hex}"
            form = ApprovalForm(
                approval_id=approval_id,
                object_ref=ref,
                initiator_id=identity.identity_id,
                scope=scope,
                required_nodes=nodes,
                state=ApprovalState.DRAFT,
                approved_steps=(),
                risk_level=risk,
                idempotency_key=key,
                policy_version=version,
            )
            self._approvals[approval_id] = form
            return form

    def _require_scope(self, form: ApprovalForm, identity: ControlledIdentity) -> None:
        if form.scope is not None and form.scope not in identity.stores:
            raise PermissionDenied("操作人无该店仓授权")

    def submit(self, approval_id: str, actor: ControlledIdentity) -> ApprovalForm:
        """提交审批单：DRAFT → PENDING，并写一条提交账本记录。"""
        with self._lock:
            version = self._require_policy_locked("审批提交")
            form = self._get_approval_locked(approval_id)
            identity = require_identity(actor)
            authorize(identity, Action.RUN)
            if identity.identity_id != form.initiator_id:
                raise PermissionDenied("仅发起人可提交审批单")
            self._require_scope(form, identity)
            if form.state is not ApprovalState.DRAFT:
                raise ApprovalStateError(_submit_state_error(form.state))

            updated = replace(form, state=ApprovalState.PENDING)
            self._append_record_locked(
                action_type=LedgerActionType.APPROVAL_SUBMIT.value,
                object_ref=form.object_ref,
                risk_level=form.risk_level,
                outcome=LedgerOutcome.SUBMITTED.value,
                approval_id=form.approval_id,
                idempotency_key=form.idempotency_key,
                policy_version=version,
            )
            self._approvals[form.approval_id] = updated
            return updated

    def approve(self, approval_id: str, actor: ControlledIdentity) -> ApprovalForm:
        """按当前节点批准：节点授权、不得自审、节点人员互异、串行推进。"""
        with self._lock:
            version = self._require_policy_locked("审批批准")
            form = self._get_approval_locked(approval_id)
            identity = require_identity(actor)
            if form.state is not ApprovalState.PENDING:
                raise ApprovalStateError(_approve_state_error(form.state))

            node = form.current_node
            if node is None:
                raise ApprovalStateError("审批单当前没有待审批节点，操作被拒绝")
            self._require_scope(form, identity)
            if identity.identity_id == form.initiator_id:
                raise PermissionDenied("发起人不得自审，批准被拒绝")
            authorize(identity, Action.APPROVE, approval_node=node.value)
            if identity.identity_id in form.approved_by:
                raise PermissionDenied(
                    "审批节点人员须互异，同一人员不得批准多个节点，操作被拒绝"
                )

            steps = form.approved_steps + (
                ApprovedStep(node=node, approver_id=identity.identity_id),
            )
            new_state = (
                ApprovalState.APPROVED
                if len(steps) == len(form.required_nodes)
                else ApprovalState.PENDING
            )
            updated = replace(form, state=new_state, approved_steps=steps)
            self._append_record_locked(
                action_type=LedgerActionType.APPROVAL_APPROVE.value,
                object_ref=form.object_ref,
                risk_level=form.risk_level,
                outcome=LedgerOutcome.APPROVED.value,
                approval_id=form.approval_id,
                idempotency_key=form.idempotency_key,
                policy_version=version,
            )
            self._approvals[form.approval_id] = updated
            return updated

    def reject(self, approval_id: str, actor: ControlledIdentity) -> ApprovalForm:
        """驳回审批单：任一非终态环节可驳回，进入 REJECTED 终态。"""
        with self._lock:
            version = self._require_policy_locked("审批驳回")
            form = self._get_approval_locked(approval_id)
            identity = require_identity(actor)
            if form.state in (ApprovalState.REJECTED, ApprovalState.EXECUTED):
                raise ApprovalStateError(_reject_state_error(form.state))
            self._require_scope(form, identity)
            if identity.identity_id == form.initiator_id:
                raise PermissionDenied(
                    "发起人不得驳回本人发起的审批单，须由节点审批人驳回，操作被拒绝"
                )

            if form.state is ApprovalState.PENDING:
                node = form.current_node
                if node is None:
                    raise ApprovalStateError("审批单当前没有待审批节点，操作被拒绝")
                authorize(identity, Action.APPROVE, approval_node=node.value)
            else:
                # DRAFT 或 APPROVED（待执行）阶段：任一所需节点授权且非发起人可驳回。
                authorized = False
                for node in form.required_nodes:
                    try:
                        authorize(identity, Action.APPROVE, approval_node=node.value)
                    except PermissionDenied:
                        continue
                    authorized = True
                    break
                if not authorized:
                    raise PermissionDenied(
                        "该身份未获所需审批节点授权，无法驳回，操作被拒绝"
                    )

            updated = replace(form, state=ApprovalState.REJECTED)
            self._append_record_locked(
                action_type=LedgerActionType.APPROVAL_REJECT.value,
                object_ref=form.object_ref,
                risk_level=form.risk_level,
                outcome=LedgerOutcome.REJECTED.value,
                approval_id=form.approval_id,
                idempotency_key=form.idempotency_key,
                policy_version=version,
            )
            self._approvals[form.approval_id] = updated
            return updated

    def execute(
        self,
        approval_id: str,
        actor: ControlledIdentity,
        *,
        erp_writer: Callable[[ApprovalForm], object] | None = None,
    ) -> ApprovalForm:
        """执行已批准审批单：APPROVED → EXECUTED。

        无回调时仅演练审批迁移，记录 approval_execute。模拟 ERP 回调确认成功
        后由本方法记录 erp_write。回调须在失败时抛异常，此时状态和账本不变。
        """
        with self._lock:
            version = self._require_policy_locked("审批执行")
            form = self._get_approval_locked(approval_id)
            identity = require_identity(actor)
            authorize(identity, Action.RUN)
            if form.state is not ApprovalState.APPROVED:
                raise ApprovalStateError(_execute_state_error(form.state))
            if erp_writer is not None and not callable(erp_writer):
                raise ApprovalError("ERP 写入模拟回调无效，操作被拒绝")

            if form.scope is not None and erp_writer is None:
                raise ApprovalError("已绑定店仓的审批单须提供模拟 ERP 回调")
            action = LedgerActionType.APPROVAL_EXECUTE
            if erp_writer is not None:
                if form.scope is None or not isinstance(self._erp_registry, ErpRegistry):
                    raise PermissionDenied("缺少审批单店仓范围或 ERP 授权表")
                authorization = self._erp_registry.authorization_for(identity)
                if form.scope not in effective_stores(identity, authorization):
                    raise PermissionDenied("执行人无该店仓的双方授权")
                require_erp_interface(authorization, "erp_write")
                if form.idempotency_key in self._written_keys:
                    raise ApprovalStateError("该幂等键已完成模拟 ERP 写入，禁止重复执行")
                action = LedgerActionType.ERP_WRITE

            updated = replace(form, state=ApprovalState.EXECUTED)
            self._append_record_locked(
                action_type=action.value,
                before_publish=(lambda: erp_writer(form)) if erp_writer is not None else None,
                object_ref=form.object_ref,
                risk_level=form.risk_level,
                outcome=LedgerOutcome.EXECUTED.value,
                approval_id=form.approval_id,
                idempotency_key=form.idempotency_key,
                policy_version=version,
            )
            if erp_writer is not None and form.idempotency_key is not None:
                self._written_keys.add(form.idempotency_key)
            self._approvals[form.approval_id] = updated
            return updated

    # ------------------------------------------------------------------
    # 受控模拟动作与策略判定入账
    # ------------------------------------------------------------------

    def record_action(
        self,
        action_type: LedgerActionType | str,
        *,
        object_ref: str,
        outcome: LedgerOutcome | str,
        risk_level: RiskLevel | str | None = None,
        approval_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> LedgerRecord:
        """为受控模拟动作追加一条账本记录（只追加、不可变）。

        缺生效策略版本、发布清单未登记或不完整时拒绝写入且不产生记录；
        审批引用必须指向本实例中存在的审批单。
        """
        with self._lock:
            normalized_action = _normalize_action_type(action_type)
            version = self._require_policy_locked(
                f"{_action_label(normalized_action)}写入"
            )
            ref = _text(object_ref, "对象引用")
            normalized_outcome = _normalize_outcome(outcome)
            if normalized_action == LedgerActionType.ERP_WRITE and normalized_outcome in (
                LedgerOutcome.SUCCESS, LedgerOutcome.EXECUTED
            ):
                raise ApprovalError("ERP 写入成功记录只能由审批执行生成")
            risk = _normalize_risk_level(risk_level)
            key = _optional_text(idempotency_key, "幂等键")
            approval_ref = self._optional_approval_ref_locked(
                approval_id, key, ref if normalized_action != LedgerActionType.REPLENISHMENT_CALC else None
            )
            return self._append_record_locked(
                action_type=normalized_action,
                object_ref=ref,
                risk_level=risk,
                outcome=normalized_outcome,
                approval_id=approval_ref,
                idempotency_key=key,
                policy_version=version,
            )

    def record_policy_decision(
        self,
        intent: ActionIntent,
        decision: PolicyDecision,
        *,
        object_ref: str,
        idempotency_key: str | None = None,
        approval_id: str | None = None,
    ) -> LedgerRecord:
        """把一次策略判定结果写入账本；拒绝与停止的判定同样留痕。

        动作类型取意图动作类型（未知类型记为 unknown，不回显输入）；
        结果为策略判定值，停止时为 stop；deny 付款意图记 outcome=deny。
        """
        with self._lock:
            version = self._require_policy_locked("策略判定写入")
            if decision.policy_version != version:
                raise PolicyVersionError("策略判定版本与生效版本不一致，禁止入账")
            raw_action = getattr(intent, "action_type", None)
            if isinstance(raw_action, ActionType):
                action_type = raw_action.value
            elif isinstance(raw_action, str) and raw_action.strip():
                try:
                    action_type = ActionType(raw_action).value
                except ValueError:
                    action_type = "unknown"
            else:
                action_type = "unknown"

            decision_outcome = getattr(decision, "outcome", None)
            if decision_outcome is None:
                outcome = LedgerOutcome.STOP.value
            else:
                raw_outcome = getattr(decision_outcome, "value", decision_outcome)
                outcome = (
                    raw_outcome
                    if isinstance(raw_outcome, str) and raw_outcome.strip()
                    else str(raw_outcome)
                )

            ref = _text(object_ref, "对象引用")
            intent_key = _optional_text(intent.idempotency_key, "幂等键")
            if intent_key is not None and idempotency_key is not None and intent_key != idempotency_key:
                raise ApprovalError("账本幂等键与原动作意图不一致")
            key = intent_key if intent_key is not None else _optional_text(idempotency_key, "幂等键")
            approval_ref = self._optional_approval_ref_locked(approval_id, key)
            risk = _normalize_risk_level(getattr(decision, "risk_level", None))
            return self._append_record_locked(
                action_type=action_type,
                object_ref=ref,
                risk_level=risk,
                outcome=outcome,
                approval_id=approval_ref,
                idempotency_key=key,
                policy_version=version,
            )
