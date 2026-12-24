"""广告建议与 L2 审批服务（FR-071、FR-072 / T-402）。

- 经营 Agent 只产出建议单：每次建议必须回答为什么改、改什么、观察多久、
  何种证据停止或回退；建议单不含执行状态或执行回执字段。〔FR-072 L2211〕
- 预算、竞价与否定词属 L2 动作；未经审批的动作请求一律拒绝并返回
  「需 L2 审批」；缺归因或无权限即阻断。〔Q-015、§9.4.6、C-03〕
- 审批复用 T-301 受控身份与节点授权：审批人须获广告审批节点授权且不得
  是发起人；自审一律拒绝。〔Q-013、Q-014、Q-015、ACC-405〕
- 获批后建议单状态为「已批准待外部执行」，仍只交付建议单，不写外部广告
  账户。模拟广告账户只用于核对写入次数恒为 0。
- 建议单、编号与审批状态保存在同进程内存，读写经同一短锁串行化，符合
  ADR-0001 的同进程状态边界；不修改传入对象，不调用广告账户写入。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from typing import Any

from access.scope import (
    Action,
    ControlledIdentity,
    PermissionDenied,
    authorize,
)

from ads.metrics import SUPPORTED_WINDOWS

from .models import (
    ACTION_LEVEL_L2,
    L2_APPROVAL_NODE,
    L2_REQUIRED_REASON,
    MISSING_ATTRIBUTION_ALTERNATIVE,
    MISSING_CURRENCY_ALTERNATIVE,
    ActionRequestResult,
    AdActionType,
    ApprovalResult,
    AuditEntry,
    Proposal,
    ProposalBlocked,
    ProposalInputError,
    ProposalRequest,
    ProposalStatus,
    coerce_action_type,
)

_REQUIRED_TEXT_FIELDS = (
    ("question", "经营问题"),
    ("target", "目标"),
    ("why", "为什么改"),
    ("change", "改什么"),
    ("observation_period", "观察多久"),
    ("stop_or_rollback_evidence", "停止或回退证据"),
)


class SimulatedAdAccount:
    """模拟广告账户边界：记录写入次数，供核对平台写入恒为 0。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._writes: list[tuple[str, Any]] = []

    @property
    def write_count(self) -> int:
        with self._lock:
            return len(self._writes)

    @property
    def writes(self) -> tuple[tuple[str, Any], ...]:
        with self._lock:
            return tuple(self._writes)

    def write(self, action: str, payload: Any = None) -> None:
        with self._lock:
            self._writes.append((action, payload))


def _actor_id(identity: object) -> str | None:
    value = getattr(identity, "identity_id", None)
    return value if isinstance(value, str) and value.strip() else None


def _validate_text_fields(request: ProposalRequest) -> None:
    for field_name, label in _REQUIRED_TEXT_FIELDS:
        value = getattr(request, field_name)
        if not isinstance(value, str) or not value.strip():
            raise ProposalInputError(f"{field_name}（{label}）不能为空")


def _validate_attribution_context(
    window: object, currency: object
) -> tuple[int, str]:
    reasons: list[str] = []
    alternatives: list[str] = []
    window_valid = False
    if window is None:
        reasons.append("缺少归因窗口，阻断广告建议")
    elif (
        isinstance(window, bool)
        or not isinstance(window, int)
        or window not in SUPPORTED_WINDOWS
    ):
        reasons.append("归因窗口仅支持 7、14 天，当前取值不受支持，阻断广告建议")
    else:
        window_valid = True
    if not window_valid:
        alternatives.append(MISSING_ATTRIBUTION_ALTERNATIVE)

    currency_valid = isinstance(currency, str) and bool(currency.strip())
    if not currency_valid:
        reasons.append("缺少币种，阻断广告建议")
        alternatives.append(MISSING_CURRENCY_ALTERNATIVE)

    if reasons:
        raise ProposalBlocked("；".join(reasons) + "；" + "；".join(alternatives))
    assert isinstance(window, int) and isinstance(currency, str)
    return window, currency.strip()


class AdProposalService:
    """同进程建议单与 L2 审批服务；只交付建议，不写广告账户。"""

    def __init__(self, *, ad_account: SimulatedAdAccount | None = None) -> None:
        self._lock = threading.Lock()
        self._proposals: dict[str, Proposal] = {}
        self._audit: list[AuditEntry] = []
        self._next_sequence = 0
        self._ad_account = ad_account if ad_account is not None else SimulatedAdAccount()

    @property
    def ad_account(self) -> SimulatedAdAccount:
        return self._ad_account

    @property
    def audit_entries(self) -> tuple[AuditEntry, ...]:
        with self._lock:
            return tuple(self._audit)

    def _append_audit_locked(
        self,
        proposal_id: str,
        event: str,
        actor_id: str | None,
        reason: str | None = None,
    ) -> None:
        self._audit.append(
            AuditEntry(
                sequence=len(self._audit) + 1,
                proposal_id=proposal_id,
                event=event,
                actor_id=actor_id,
                reason=reason,
            )
        )

    def create_proposal(
        self,
        request: ProposalRequest,
        *,
        initiator: ControlledIdentity,
    ) -> Proposal:
        """校验受控发起人与四字段，生成待审批建议单。"""
        authorize(initiator, Action.RUN)
        if not isinstance(request, ProposalRequest):
            raise ProposalInputError("建议单请求类型无效")
        _validate_text_fields(request)
        action_type = coerce_action_type(request.action_type)
        window, currency = _validate_attribution_context(
            request.attribution_window_days, request.currency
        )

        with self._lock:
            self._next_sequence += 1
            proposal_id = f"P-{self._next_sequence:04d}"
            proposal = Proposal(
                proposal_id=proposal_id,
                question=request.question,
                action_type=action_type,
                action_label=action_type.label,
                target=request.target,
                why=request.why,
                change=request.change,
                observation_period=request.observation_period,
                stop_or_rollback_evidence=request.stop_or_rollback_evidence,
                attribution_window_days=window,
                currency=currency,
                level=ACTION_LEVEL_L2,
                status=ProposalStatus.PENDING,
                initiator_id=initiator.identity_id,
            )
            self._proposals[proposal_id] = proposal
            self._append_audit_locked(
                proposal_id, "proposal_created", initiator.identity_id
            )
            return proposal

    def get_proposal(
        self,
        proposal_id: str,
        *,
        reader: ControlledIdentity,
    ) -> Proposal | None:
        """按编号读取建议单；每次读取重新校验受控身份读权限。"""
        authorize(reader, Action.READ)
        with self._lock:
            return self._proposals.get(proposal_id)

    def approve_proposal(
        self,
        proposal_id: str,
        *,
        approver: ControlledIdentity,
    ) -> ApprovalResult:
        """审批 L2 建议：须获广告节点授权、非发起人、且尚未审批。"""
        with self._lock:
            proposal = self._proposals.get(proposal_id)
            if proposal is None:
                return ApprovalResult(
                    approved=False,
                    reason="建议单不存在",
                    alternative=None,
                    proposal=None,
                )

            # 发起人与审批人为同一人时一律拒绝，即使该身份持有节点授权。
            if (
                isinstance(approver, ControlledIdentity)
                and approver.identity_id == proposal.initiator_id
            ):
                reason = "发起人不得自审，L2 审批被拒绝"
                self._append_audit_locked(
                    proposal_id, "approval_rejected", approver.identity_id, reason
                )
                return ApprovalResult(
                    approved=False,
                    reason=reason,
                    alternative="由获授权且非发起人的广告负责人审批",
                    proposal=proposal,
                )

            try:
                authorize(
                    approver,
                    Action.APPROVE,
                    approval_node=L2_APPROVAL_NODE,
                )
            except PermissionDenied:
                reason = "无权限：L2 审批须由获授权且非发起人的广告负责人完成"
                self._append_audit_locked(
                    proposal_id, "approval_rejected", _actor_id(approver), reason
                )
                return ApprovalResult(
                    approved=False,
                    reason=reason,
                    alternative="提交获授权且非发起人的广告负责人审批",
                    proposal=proposal,
                )

            if proposal.status is not ProposalStatus.PENDING:
                reason = "建议单已批准待外部执行，不可重复审批"
                self._append_audit_locked(
                    proposal_id,
                    "approval_rejected",
                    approver.identity_id,
                    reason,
                )
                return ApprovalResult(
                    approved=False,
                    reason=reason,
                    alternative=None,
                    proposal=proposal,
                )

            updated = replace(
                proposal,
                status=ProposalStatus.APPROVED_PENDING_EXTERNAL,
                approver_id=approver.identity_id,
            )
            self._proposals[proposal_id] = updated
            self._append_audit_locked(
                proposal_id, "approval_granted", approver.identity_id
            )
            return ApprovalResult(
                approved=True,
                reason=None,
                alternative=None,
                proposal=updated,
            )

    def request_action(
        self,
        proposal_id: str,
        *,
        actor: ControlledIdentity,
    ) -> ActionRequestResult:
        """请求执行 L2 动作：未获批拒绝；获批也只交付建议单，零写入。"""
        with self._lock:
            proposal = self._proposals.get(proposal_id)
            if proposal is None:
                return ActionRequestResult(
                    delivered=False,
                    rejected=True,
                    reason="建议单不存在",
                    alternative=None,
                    proposal=None,
                )

            try:
                authorize(actor, Action.RUN)
            except PermissionDenied:
                reason = "无权限，操作被拒绝"
                self._append_audit_locked(
                    proposal_id, "action_rejected", _actor_id(actor), reason
                )
                return ActionRequestResult(
                    delivered=False,
                    rejected=True,
                    reason=reason,
                    alternative="由有运行权限的受控身份发起",
                    proposal=proposal,
                )

            if proposal.status is not ProposalStatus.APPROVED_PENDING_EXTERNAL:
                reason = (
                    f"{L2_REQUIRED_REASON}：未经批准不得修改竞价、预算或否定词"
                )
                alternative = (
                    "提交获授权且非发起人的广告负责人进行 L2 审批；"
                    "获批后仅交付建议单，由外部执行"
                )
                self._append_audit_locked(
                    proposal_id, "action_rejected", actor.identity_id, reason
                )
                return ActionRequestResult(
                    delivered=False,
                    rejected=True,
                    reason=reason,
                    alternative=alternative,
                    proposal=proposal,
                )

            # 获批仍只交付建议单，不调用模拟广告账户写入。
            self._append_audit_locked(
                proposal_id, "proposal_delivered", actor.identity_id
            )
            return ActionRequestResult(
                delivered=True,
                rejected=False,
                reason=None,
                alternative=None,
                proposal=proposal,
            )


__all__ = ("AdProposalService", "SimulatedAdAccount")
