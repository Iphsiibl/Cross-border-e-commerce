"""判定动作风险与审批链（T-306，FR-030、FR-031）。

风险分级（FR-030）按 CNY 原始金额分档，不按展示舍入后的值比较：
- 低于 10000 → low；10000 至 500000 含两端 → medium；高于 500000 → high。
  〔§9.2.4 L2679-2682、Q-023〕
- 金额缺失、无法解析、非有限或为负时停止并返回原因，不按 0 分档（C-04）。
- 金额使用 Decimal 定点运算，禁止从浮点构造（ADR-0002）。

策略判定（FR-031）按首版固定半自动档决策：
- 付款动作始终 deny，只读动作始终 auto 且无审批人。〔§9.2.6 L2706、C-02〕
- 写操作 LOW/MEDIUM → approval（采购经理）；HIGH → multi_approval
  （采购经理、财务、负责人串行）。〔§9.2.6 L2703、Q-007〕
- 审批按节点授权，业务角色不自动获得审批权；多审节点人员互异且发起人
  不得自审（含单审）。〔Q-014、Q-014 结论、FR-036〕
- 未知动作类型 deny 并说明原因；缺少合规审批人时按安全默认拒绝，不跳过
  自审或互异约束。
- 切档与跨版本复算随 FR-038、FR-039 另评。〔Q-007〕

风险分档复用 T-304 的原值校验和阈值。首版发布清单 POLICY_RELEASE 同时登记
该阈值与固定半自动矩阵（Q-007、Q-054）。

只读判定，无副作用：每次调用使用局部变量，不修改传入的金额、身份或
审批人池，可并发重入。判定结果写入账本（FR-033）由后续任务承接。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType

from access.scope import (
    Action,
    ControlledIdentity,
    PermissionDenied,
    authorize,
)
from supply.route import (
    LOW_TIER_MAX_CNY,
    MIDDLE_TIER_MAX_CNY,
    ROUTE_POLICY_VERSION,
    RiskLevel,
    classify_cny_amount,
)


class ActionType(StrEnum):
    """动作类型：决定 §9.2.6 矩阵所用行（只读、写、付款）。"""

    READ = "read"
    WRITE = "write"
    PAYMENT = "payment"


class PolicyOutcome(StrEnum):
    """策略判定（FR-031 输出，L1378）。"""

    AUTO = "auto"
    APPROVAL = "approval"
    MULTI_APPROVAL = "multi_approval"
    DENY = "deny"


class ApprovalNode(StrEnum):
    """审批链节点（Q-014、§9.2.4）。节点值即受控身份的节点授权标识。"""

    PURCHASE_MANAGER = "purchase_manager"
    FINANCE_REVIEW = "finance_review"
    OWNER = "owner"

    @property
    def label(self) -> str:
        """对外可读的审批节点名称（§9.2.4 审批链）。"""
        return _NODE_LABELS[self]


_NODE_LABELS: Mapping[ApprovalNode, str] = MappingProxyType(
    {
        ApprovalNode.PURCHASE_MANAGER: "采购经理",
        ApprovalNode.FINANCE_REVIEW: "财务",
        ApprovalNode.OWNER: "负责人",
    }
)

#: 单审审批链：采购经理。〔§9.2.4 L2682、Q-014〕
SINGLE_APPROVAL_CHAIN = (ApprovalNode.PURCHASE_MANAGER,)

#: 多审审批链（串行顺序）：采购经理、财务、负责人。〔§9.2.4 L2683、Q-014〕
MULTI_APPROVAL_CHAIN = (
    ApprovalNode.PURCHASE_MANAGER,
    ApprovalNode.FINANCE_REVIEW,
    ApprovalNode.OWNER,
)


@dataclass(frozen=True)
class PolicyRelease:
    """Q-054 首版策略发布清单。"""

    version: str
    thresholds_cny: tuple[Decimal, Decimal]
    read_outcome: PolicyOutcome
    payment_outcome: PolicyOutcome
    write_approvals: Mapping[RiskLevel, tuple[PolicyOutcome, tuple[ApprovalNode, ...]]]


POLICY_RELEASE = PolicyRelease(
    version=ROUTE_POLICY_VERSION,
    thresholds_cny=(LOW_TIER_MAX_CNY, MIDDLE_TIER_MAX_CNY),
    read_outcome=PolicyOutcome.AUTO,
    payment_outcome=PolicyOutcome.DENY,
    write_approvals=MappingProxyType({
        RiskLevel.LOW: (PolicyOutcome.APPROVAL, SINGLE_APPROVAL_CHAIN),
        RiskLevel.MEDIUM: (PolicyOutcome.APPROVAL, SINGLE_APPROVAL_CHAIN),
        RiskLevel.HIGH: (PolicyOutcome.MULTI_APPROVAL, MULTI_APPROVAL_CHAIN),
    }),
)
POLICY_VERSION = POLICY_RELEASE.version


@dataclass(frozen=True)
class ActionIntent:
    """动作意图（FR-031 输入，L1373）。

    可撤销性与幂等键随意图携带，供下游审批、采购与账本使用；FR-031 的
    策略矩阵本身不据此改变判定（切档不在本版范围，Q-007）。
    """

    action_type: ActionType | str | None
    amount_cny: Decimal | int | str | None = None
    reversibility: bool | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True)
class RiskAssessment:
    """一次风险分级结果：风险等级或停止原因（二者恰有一个给出）。"""

    risk_level: RiskLevel | None
    amount_cny: Decimal | None
    action_type: ActionType | str | None
    stop_reason: str | None
    policy_version: str = POLICY_VERSION

    @property
    def stopped(self) -> bool:
        """金额缺失或非法而停止时为真，此时不给出风险等级。"""
        return self.stop_reason is not None


@dataclass(frozen=True)
class ApproverAssignment:
    """一个审批节点与其获授权审批人。"""

    node: ApprovalNode
    approver_id: str

    @property
    def label(self) -> str:
        """节点可读名称（采购经理、财务、负责人）。"""
        return self.node.label


@dataclass(frozen=True)
class PolicyDecision:
    """一次策略判定结果（FR-031 输出）。"""

    outcome: PolicyOutcome | None
    risk_level: RiskLevel | None
    approvers: tuple[ApproverAssignment, ...]
    reason: str | None
    stop_reason: str | None
    policy_version: str = POLICY_VERSION

    @property
    def stopped(self) -> bool:
        """因金额缺失等前置条件停止、未给出策略判定时为真。"""
        return self.stop_reason is not None

    @property
    def approver_ids(self) -> tuple[str, ...]:
        """按审批链顺序排列的审批人身份标识。"""
        return tuple(item.approver_id for item in self.approvers)

    @property
    def approver_labels(self) -> tuple[str, ...]:
        """按审批链顺序排列的节点名称（采购经理、财务、负责人）。"""
        return tuple(item.label for item in self.approvers)


def assess_risk(
    amount_cny: Decimal | int | str | None,
    action_type: ActionType | str | None = None,
) -> RiskAssessment:
    """按 CNY 原值判定风险等级；金额缺失或非法时返回停止原因而不给等级。

    动作类型随结果记录用于追溯；风险档位本身只由金额区间决定（§9.2.4）。
    ``float`` 与 ``bool`` 金额按 ADR-0002 直接拒绝（抛 ``TypeError``）。
    """
    try:
        value, risk_level = classify_cny_amount(amount_cny)
    except ValueError as exc:
        return RiskAssessment(
            risk_level=None,
            amount_cny=None,
            action_type=action_type,
            stop_reason=str(exc),
        )
    return RiskAssessment(
        risk_level=risk_level,
        amount_cny=value,
        action_type=action_type,
        stop_reason=None,
        policy_version=POLICY_VERSION,
    )


def _coerce_action_type(value: object) -> ActionType | None:
    """识别枚举内动作类型；不在枚举内返回 None，由策略判定拒绝并说明。"""
    if isinstance(value, ActionType):
        return value
    if isinstance(value, str):
        try:
            return ActionType(value)
        except ValueError:
            return None
    return None


def _require_identity(identity: object, label: str) -> ControlledIdentity:
    """校验受控身份；身份不明时按 FR-036 拒绝，不暴露实现细节。"""
    if not isinstance(identity, ControlledIdentity):
        raise PermissionDenied(f"{label}身份不明，操作被拒绝")
    identity_id = getattr(identity, "identity_id", None)
    if not isinstance(identity_id, str) or not identity_id.strip():
        raise PermissionDenied(f"{label}身份标识无效，操作被拒绝")
    return identity


def _authorized_for_node(identity: ControlledIdentity, node: ApprovalNode) -> bool:
    """复用 T-301 的节点授权校验：仅持有该节点授权的身份可审批该节点。"""
    try:
        authorize(identity, Action.APPROVE, approval_node=node.value)
    except PermissionDenied:
        return False
    return True


def _match_nodes(
    nodes: tuple[ApprovalNode, ...],
    candidates: dict[ApprovalNode, list[ControlledIdentity]],
) -> dict[ApprovalNode, ControlledIdentity] | None:
    """为每个节点分配互异的审批人，保证节点人员互异（Q-014）。

    节点最多三个，采用带回溯的确定性匹配，避免首配贪心在授权重叠时漏掉
    存在的互异方案。候选人已按身份标识排序，结果可复现。
    """
    chosen: dict[ApprovalNode, ControlledIdentity] = {}
    used: set[str] = set()

    def backtrack(index: int) -> bool:
        if index == len(nodes):
            return True
        node = nodes[index]
        for identity in candidates[node]:
            if identity.identity_id in used:
                continue
            used.add(identity.identity_id)
            chosen[node] = identity
            if backtrack(index + 1):
                return True
            used.remove(identity.identity_id)
            del chosen[node]
        return False

    if not backtrack(0):
        return None
    return dict(chosen)


def _resolve_approvers(
    nodes: tuple[ApprovalNode, ...],
    initiator: object,
    approvers: object,
) -> tuple[tuple[ApproverAssignment, ...] | None, str | None]:
    """按节点授权、节点互异与不得自审解析审批链。"""
    if initiator is None:
        return None, "缺少发起人身份，无法校验发起人不得自审，策略拒绝"
    initiator_identity = _require_identity(initiator, "发起人")

    if isinstance(approvers, (str, bytes)) or not isinstance(approvers, Sequence):
        raise PermissionDenied("审批人集合无效，操作被拒绝")
    pool = sorted(
        (_require_identity(candidate, "审批人") for candidate in approvers),
        key=lambda item: item.identity_id,
    )

    candidates: dict[ApprovalNode, list[ControlledIdentity]] = {}
    for node in nodes:
        eligible: list[ControlledIdentity] = []
        seen_ids: set[str] = set()
        for identity in pool:
            if identity.identity_id == initiator_identity.identity_id:
                continue
            if identity.identity_id in seen_ids:
                continue
            if _authorized_for_node(identity, node):
                eligible.append(identity)
                seen_ids.add(identity.identity_id)
        candidates[node] = eligible

    missing = [node for node in nodes if not candidates[node]]
    if missing:
        labels = "、".join(node.label for node in missing)
        return None, f"没有获授权可审批「{labels}」节点且非发起人的审批人，策略拒绝"

    matched = _match_nodes(nodes, candidates)
    if matched is None:
        return None, "无法在节点间分配互异且非发起人的审批人，策略拒绝"

    assignments = tuple(
        ApproverAssignment(node=node, approver_id=matched[node].identity_id)
        for node in nodes
    )
    return assignments, None


def decide_action_policy(
    intent: ActionIntent,
    *,
    initiator: ControlledIdentity | None = None,
    approvers: Sequence[ControlledIdentity] = (),
) -> PolicyDecision:
    """按动作类型与风险等级判定策略结果与所需审批人（FR-031）。

    - 未知动作类型：``deny`` 并说明原因。
    - ``read``：始终 ``auto``，无审批人（不要求金额）。
    - ``payment``：始终 ``deny``（安全底线）。
    - ``write``：先按 FR-030 分级；金额缺失/非法时停止（``outcome is None``
      且 ``stop_reason`` 非空），否则按固定半自动档给出 ``approval`` 或
      ``multi_approval``，并从获节点授权且非发起人的审批人中分配互异的
      审批人。找不到合规审批链时按安全默认 ``deny`` 并说明。

    只读判定，不修改参数，可并发调用。
    """
    action = _coerce_action_type(intent.action_type)
    if action is None:
        return PolicyDecision(
            outcome=PolicyOutcome.DENY,
            risk_level=None,
            approvers=(),
            reason="未知动作类型，策略拒绝执行",
            stop_reason=None,
            policy_version=POLICY_VERSION,
        )

    try:
        risk = assess_risk(intent.amount_cny, action)
    except TypeError as exc:
        risk = RiskAssessment(None, None, action, str(exc))

    if action is ActionType.READ:
        return PolicyDecision(
            outcome=POLICY_RELEASE.read_outcome,
            risk_level=risk.risk_level,
            approvers=(),
            reason=None,
            stop_reason=None,
            policy_version=POLICY_VERSION,
        )

    if action is ActionType.PAYMENT:
        return PolicyDecision(
            outcome=POLICY_RELEASE.payment_outcome,
            risk_level=risk.risk_level,
            approvers=(),
            reason="付款动作始终拒绝（安全底线）",
            stop_reason=None,
            policy_version=POLICY_VERSION,
        )

    # 写操作：金额缺失或非法时停止，不按 0 分档。
    if risk.stop_reason is not None:
        return PolicyDecision(
            outcome=None,
            risk_level=None,
            approvers=(),
            reason=None,
            stop_reason=risk.stop_reason,
            policy_version=POLICY_VERSION,
        )

    assert risk.risk_level is not None
    outcome, chain = POLICY_RELEASE.write_approvals[risk.risk_level]

    assignments, denial_reason = _resolve_approvers(chain, initiator, approvers)
    if assignments is None:
        return PolicyDecision(
            outcome=PolicyOutcome.DENY,
            risk_level=risk.risk_level,
            approvers=(),
            reason=denial_reason,
            stop_reason=None,
            policy_version=POLICY_VERSION,
        )
    return PolicyDecision(
        outcome=outcome,
        risk_level=risk.risk_level,
        approvers=assignments,
        reason=None,
        stop_reason=None,
        policy_version=POLICY_VERSION,
    )


__all__ = [
    "ActionIntent",
    "ActionType",
    "ApprovalNode",
    "ApproverAssignment",
    "MULTI_APPROVAL_CHAIN",
    "POLICY_RELEASE",
    "POLICY_VERSION",
    "PolicyDecision",
    "PolicyOutcome",
    "RiskAssessment",
    "RiskLevel",
    "SINGLE_APPROVAL_CHAIN",
    "assess_risk",
    "decide_action_policy",
]
