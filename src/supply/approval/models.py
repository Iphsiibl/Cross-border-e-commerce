"""审批状态机与动作账本的不可变数据模型（T-307，FR-032、FR-033）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping

from access.scope.identity import StoreKey
from supply.policy import ApprovalNode, RiskLevel

#: Q-027：首版账本仅同进程内存保留，必须提示重启失效，不承诺跨重启审计。
LEDGER_RESTART_NOTICE = (
    "动作账本仅保存在当前进程内存中，进程重启后丢失，不提供跨重启审计。"
)


class ApprovalError(Exception):
    """审批或账本操作失败的可读异常基类。"""


class ApprovalStateError(ApprovalError):
    """非法状态迁移（含跳步、重复操作、终态再操作）时抛出。"""


class PolicyVersionError(ApprovalError):
    """缺少生效策略版本、未登记或发布清单不完整时禁止写入。"""


class ApprovalState(StrEnum):
    """审批单状态（FR-032、S-001 §9.2.5）。"""

    DRAFT = "DRAFT"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    EXECUTED = "EXECUTED"
    REJECTED = "REJECTED"


class LedgerActionType(StrEnum):
    """动作账本的常用动作类型（FR-033、S-001 §14.1.2）。"""

    REPLENISHMENT_CALC = "replenishment_calc"
    PO_CREATE = "po_create"
    APPROVAL_SUBMIT = "approval_submit"
    APPROVAL_APPROVE = "approval_approve"
    APPROVAL_REJECT = "approval_reject"
    APPROVAL_EXECUTE = "approval_execute"
    ERP_WRITE = "erp_write"

    @property
    def label(self) -> str:
        """可读动作名称，用于错误提示。"""
        return _ACTION_LABELS[self]


_ACTION_LABELS: Mapping[LedgerActionType, str] = MappingProxyType(
    {
        LedgerActionType.REPLENISHMENT_CALC: "补货计算",
        LedgerActionType.PO_CREATE: "PO 创建",
        LedgerActionType.APPROVAL_SUBMIT: "审批提交",
        LedgerActionType.APPROVAL_APPROVE: "审批批准",
        LedgerActionType.APPROVAL_REJECT: "审批驳回",
        LedgerActionType.APPROVAL_EXECUTE: "审批执行",
        LedgerActionType.ERP_WRITE: "ERP 写入",
    }
)


class LedgerOutcome(StrEnum):
    """动作账本的常用结果值（FR-033；deny 见 ACC-223）。"""

    SUCCESS = "success"
    DENY = "deny"
    STOP = "stop"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    DUPLICATE = "duplicate"
    FAILED = "failed"


@dataclass(frozen=True)
class ApprovedStep:
    """一次已生效的节点批准记录。"""

    node: ApprovalNode
    approver_id: str


@dataclass(frozen=True)
class ApprovalForm:
    """不可变审批单快照（FR-032；§14.1.2 审批单数据对象）。"""

    approval_id: str
    object_ref: str
    initiator_id: str
    required_nodes: tuple[ApprovalNode, ...]
    state: ApprovalState
    approved_steps: tuple[ApprovedStep, ...] = ()
    risk_level: RiskLevel | None = None
    idempotency_key: str | None = None
    policy_version: str = ""
    scope: StoreKey | None = None

    @property
    def intent_id(self) -> str:
        """审批对象引用（§14.1.2 的 intent_id 对应账本 object_ref）。"""
        return self.object_ref

    @property
    def required_approvers(self) -> tuple[str, ...]:
        """所需审批节点的对外值序列。"""
        return tuple(node.value for node in self.required_nodes)

    @property
    def current_node(self) -> ApprovalNode | None:
        """PENDING 状态下当前待审批节点；其余状态为 None。"""
        if self.state is not ApprovalState.PENDING:
            return None
        if len(self.approved_steps) >= len(self.required_nodes):
            return None
        return self.required_nodes[len(self.approved_steps)]

    @property
    def approved_by(self) -> tuple[str, ...]:
        """按顺序记录的已批准人员标识。"""
        return tuple(step.approver_id for step in self.approved_steps)


@dataclass(frozen=True)
class LedgerRecord:
    """不可变动作账本记录（FR-033、S-001 §14.1.2）。"""

    record_id: str
    action_type: str
    object_ref: str
    risk_level: RiskLevel | None
    outcome: str
    approval_id: str | None
    idempotency_key: str | None
    policy_version: str
    created_at: datetime
