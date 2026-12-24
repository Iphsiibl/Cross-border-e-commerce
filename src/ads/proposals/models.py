"""广告建议与拒绝/阻断的数据模型（FR-071、FR-072 / T-402）。

口径来源：
- 低样本门槛：点击不足 30、归因订单不足 3、归因窗口未成熟任一成立即不下
  统计结论，并注明「风险约束，非统计结论」。〔Q-032、§9.4.3 L2831〕
- 归因窗口或币种缺失时阻断相关金额分析，替代建议为补齐后按 FR-059 分组。
  〔FR-071 L2190、FR-059、Q-057～Q-059〕
- 预算、竞价与否定词调整属 L2 动作，须由获授权且非发起人的广告负责人
  审批；审批按节点授权，与业务角色正交；平台只交付建议单，不写广告账户。
  〔§9.4.6 L2860、Q-014、Q-015、C-03〕
- 建议单只回答为什么改、改什么、观察多久、何种证据停止或回退，不含执行
  状态或执行回执字段。〔FR-072 L2211、异常与边界〕
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Mapping

from ads.metrics import AdFact, AdScope

#: 低样本门槛（Q-032、ACC-404）。
MIN_CLICKS = 30
MIN_ATTRIBUTED_ORDERS = 3

#: 样本不足时的替代建议理由标注（FR-071、ACC-404）。
LOW_SAMPLE_NOTE = "风险约束，非统计结论"

#: 未获 L2 审批的动作请求拒绝原因（FR-071、ACC-043）。
L2_REQUIRED_REASON = "需 L2 审批"

#: 广告 L2 审批节点标识；审批与业务角色正交，仅持有该节点授权的身份可审批。
#: 〔§5.1 L208、§9.4.6、Q-014、Q-015〕
L2_APPROVAL_NODE = "ads_manager"
L2_APPROVER_LABEL = "广告负责人"

#: L2 动作级别（独立于采购风险档，Q-015）。
ACTION_LEVEL_L2 = "L2"

#: 归因窗口缺失时合计请求的替代建议（FR-071、ACC-406）。
MISSING_ATTRIBUTION_ALTERNATIVE = "补齐归因窗口后按 FR-059 分组"
MISSING_CURRENCY_ALTERNATIVE = "补齐币种后按 FR-059 分组"

PROPOSAL_STATUS_PENDING = "待审批"
PROPOSAL_STATUS_APPROVED = "已批准待外部执行"


class ProposalInputError(ValueError):
    """输入非法：字段缺失、类型错误或不支持的取值。"""


class ProposalBlocked(ProposalInputError):
    """前置条件阻断：例如归因窗口或币种缺失。"""


class AdActionType(StrEnum):
    """广告外部修改动作；首版仅纳入 L2 三类（Q-015）。"""

    BID = "bid"
    BUDGET = "budget"
    NEGATIVE_KEYWORD = "negative_keyword"

    @property
    def label(self) -> str:
        return _ACTION_LABELS[self]


_ACTION_LABELS: Mapping[AdActionType, str] = MappingProxyType(
    {
        AdActionType.BID: "修改竞价",
        AdActionType.BUDGET: "修改预算",
        AdActionType.NEGATIVE_KEYWORD: "添加否定词",
    }
)


class ProposalStatus(StrEnum):
    """建议单审批状态；不表示广告账户执行状态。"""

    PENDING = PROPOSAL_STATUS_PENDING
    APPROVED_PENDING_EXTERNAL = PROPOSAL_STATUS_APPROVED


def coerce_action_type(value: object) -> AdActionType:
    """接受动作代码或中文名称，其余一律按输入错误拒绝。"""
    if isinstance(value, AdActionType):
        return value
    if isinstance(value, str):
        text = value.strip()
        for action in AdActionType:
            if text in (action.value, action.label):
                return action
    supported = "、".join(f"{a.label}({a.value})" for a in AdActionType)
    raise ProposalInputError(f"动作类型非法：仅支持 {supported}")


@dataclass(frozen=True)
class SampleInfo:
    """样本情况（FR-071 输入）。归因成熟度未知用 None 表示。"""

    clicks: int
    attributed_orders: int
    attribution_mature: bool | None


@dataclass(frozen=True)
class SearchTermClaimRequest:
    """搜索词结论请求，默认断言搜索词无效。"""

    search_term: str
    sample: SampleInfo
    claim: str = "断言无效"


@dataclass(frozen=True)
class SearchTermClaimDecision:
    """搜索词断言裁决：拒绝原因与替代建议，而非统计结论。"""

    search_term: str
    claim: str
    rejected: bool
    reason: str | None
    alternative: str | None
    risk_note: str | None
    statistical_conclusion_allowed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "search_term": self.search_term,
            "claim": self.claim,
            "rejected": self.rejected,
            "reason": self.reason,
            "alternative": self.alternative,
            "risk_note": self.risk_note,
            "statistical_conclusion_allowed": self.statistical_conclusion_allowed,
        }


@dataclass(frozen=True)
class AggregateRequest:
    """合计请求：对一组投放记录请求单一合计指标。"""

    records: tuple[AdFact, ...] | list[AdFact]
    metric: str = "acos"
    scope: AdScope | None = None
    observation_cutoff: date | None = None


@dataclass(frozen=True)
class AggregateDecision:
    """合计裁决；被阻断时 value 与 display 均为 None，不输出指标数值。"""

    metric: str
    blocked: bool
    reason: str | None
    alternative: str | None
    value: Decimal | None
    display: str | None
    reasons: tuple[str, ...] = ()
    observation_cutoff: date | None = None
    attribution_mature: bool | None = None
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "blocked": self.blocked,
            "reason": self.reason,
            "alternative": self.alternative,
            "value": None if self.value is None else str(self.value),
            "display": self.display,
            "observation_cutoff": self.observation_cutoff.isoformat() if self.observation_cutoff else None,
            "attribution_mature": self.attribution_mature,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class ProposalRequest:
    """建议单请求：四个必答字段 + 归因窗口/币种上下文 + 受控发起人另传。"""

    question: str
    action_type: AdActionType | str
    target: str
    why: str
    change: str
    observation_period: str
    stop_or_rollback_evidence: str
    attribution_window_days: int | None
    currency: str | None


@dataclass(frozen=True)
class Proposal:
    """广告建议单。只含建议与审批状态，不含执行状态或执行回执字段。"""

    proposal_id: str
    question: str
    action_type: AdActionType
    action_label: str
    target: str
    why: str
    change: str
    observation_period: str
    stop_or_rollback_evidence: str
    attribution_window_days: int
    currency: str
    level: str
    status: ProposalStatus
    initiator_id: str
    approver_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "question": self.question,
            "action_type": self.action_type.value,
            "action_label": self.action_label,
            "target": self.target,
            "why": self.why,
            "change": self.change,
            "observation_period": self.observation_period,
            "stop_or_rollback_evidence": self.stop_or_rollback_evidence,
            "attribution_window_days": self.attribution_window_days,
            "currency": self.currency,
            "level": self.level,
            "status": self.status.value,
            "initiator_id": self.initiator_id,
            "approver_id": self.approver_id,
        }


@dataclass(frozen=True)
class ApprovalResult:
    """L2 审批结果。权限不足时不提供建议单快照。"""

    approved: bool
    reason: str | None
    alternative: str | None
    proposal: Proposal | None


@dataclass(frozen=True)
class ActionRequestResult:
    """动作请求结果；获批也只交付建议单，不产生广告账户写入。"""

    delivered: bool
    rejected: bool
    reason: str | None
    alternative: str | None
    proposal: Proposal | None


@dataclass(frozen=True)
class AuditEntry:
    """建议单审批与动作请求的只追加审计记录（同进程内存）。"""

    sequence: int
    proposal_id: str
    event: str
    actor_id: str | None
    reason: str | None = None


__all__ = (
    "ACTION_LEVEL_L2",
    "AdActionType",
    "AggregateDecision",
    "AggregateRequest",
    "ApprovalResult",
    "AuditEntry",
    "ActionRequestResult",
    "L2_APPROVAL_NODE",
    "L2_APPROVER_LABEL",
    "L2_REQUIRED_REASON",
    "LOW_SAMPLE_NOTE",
    "MIN_ATTRIBUTED_ORDERS",
    "MIN_CLICKS",
    "MISSING_ATTRIBUTION_ALTERNATIVE",
    "MISSING_CURRENCY_ALTERNATIVE",
    "PROPOSAL_STATUS_APPROVED",
    "PROPOSAL_STATUS_PENDING",
    "Proposal",
    "ProposalBlocked",
    "ProposalInputError",
    "ProposalRequest",
    "ProposalStatus",
    "SampleInfo",
    "SearchTermClaimDecision",
    "SearchTermClaimRequest",
    "coerce_action_type",
)
