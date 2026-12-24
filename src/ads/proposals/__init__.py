"""广告建议与 L2 审批（FR-071、FR-072 / T-402）。

公开接口：
- ``evaluate_aggregate_request``：拒绝缺归因窗口或币种的合计请求，并给出
  替代建议、不输出指标数值（FR-071、ACC-406）。
- ``evaluate_search_term_claim``：低样本或归因未成熟时拒绝断言无效，
  替代建议为继续观察与预算上限并注明「风险约束，非统计结论」（ACC-404）。
- ``AdProposalService``：生成建议单、校验四必答字段与归因上下文、对
  预算/竞价/否定词执行 L2 审批（禁止自审、节点授权）并只交付建议单；
  模拟广告账户写入次数恒为 0（ACC-043、ACC-405、ACC-407、ACC-408）。
- ``SimulatedAdAccount``：仅记录写入次数的广告账户边界替身。

权限复用 T-301 ``access.scope`` 的受控身份与节点授权，调用方不得自报角色。
"""

from .evaluation import evaluate_aggregate_request, evaluate_search_term_claim
from .models import (
    ACTION_LEVEL_L2,
    L2_APPROVAL_NODE,
    L2_APPROVER_LABEL,
    L2_REQUIRED_REASON,
    LOW_SAMPLE_NOTE,
    MIN_ATTRIBUTED_ORDERS,
    MIN_CLICKS,
    MISSING_ATTRIBUTION_ALTERNATIVE,
    MISSING_CURRENCY_ALTERNATIVE,
    PROPOSAL_STATUS_APPROVED,
    PROPOSAL_STATUS_PENDING,
    ActionRequestResult,
    AdActionType,
    AggregateDecision,
    AggregateRequest,
    ApprovalResult,
    AuditEntry,
    Proposal,
    ProposalBlocked,
    ProposalInputError,
    ProposalRequest,
    ProposalStatus,
    SampleInfo,
    SearchTermClaimDecision,
    SearchTermClaimRequest,
)
from .service import AdProposalService, SimulatedAdAccount

__all__ = [
    "ACTION_LEVEL_L2",
    "ActionRequestResult",
    "AdActionType",
    "AdProposalService",
    "AggregateDecision",
    "AggregateRequest",
    "ApprovalResult",
    "AuditEntry",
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
    "SimulatedAdAccount",
    "evaluate_aggregate_request",
    "evaluate_search_term_claim",
]
