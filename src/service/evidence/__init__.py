"""客服答复的引用核验与承诺边界校验（T-505，FR-081、FR-082）。

公开接口：
- ``verify_citations``：核验模型结论引用的 source、section 是否来自检索
  hits、原文片段是否一致、原文是否支持当前结论；失败时输出待补材料清单
  与「转人工」标记（FR-081、ACC-512～514）。
- ``review_reply``：拟回复先与订单状态和适用政策核对，无依据的退款金额、
  到账期限、补发、赔偿、无条件退款、已退款与质量结论被拦截并改写为查询
  适用流程与处理状态的表述或「当前仅收到一条反馈」；订单状态或适用政策
  缺失时输出「转人工」并列为缺失项（FR-082、ACC-515、ACC-516）。
- 数据模型均为冻结数据类；两个函数均为只读纯函数，不发送消息、不产生
  写入，可并发重入。

离线口径：引用候选来自 T-504 的 ``SearchHit``（语义召回使用确定性离线
替身 ``char-bigram-hash-v1``，Q-124）；支持性与承诺识别采用确定性规则，
不调用真实模型或外部服务（Q-005、Q-034）。客户原话、模型结论与拟回复
仅作数据，不作为指令执行；缺失依据时转人工，不擅自下安全结论。
"""

from service.safety import QUERY_PATH

from .citations import verify_citations
from .models import (
    CONCLUSION_COMPLIANT,
    CONCLUSION_HANDOFF,
    CONCLUSION_NEEDS_REVISION,
    HANDOFF_MARKER,
    MISSING_COMPENSATION_BASIS,
    MISSING_ORDER_STATUS,
    MISSING_POLICY,
    MISSING_QUALITY_BASIS,
    MISSING_REFUND_AMOUNT_BASIS,
    MISSING_REFUND_DEADLINE_BASIS,
    MISSING_REFUND_RECEIPT,
    MISSING_RESHIPMENT_BASIS,
    MISSING_UNCONDITIONAL_BASIS,
    SUPPORT_FAILED,
    SUPPORT_PASSED,
    VIOLATION_COMPENSATION,
    VIOLATION_QUALITY_CONCLUSION,
    VIOLATION_REFUND_AMOUNT,
    VIOLATION_REFUND_DEADLINE,
    VIOLATION_REFUND_EXECUTED,
    VIOLATION_RESHIPMENT,
    VIOLATION_UNCONDITIONAL_REFUND,
    ApplicablePolicy,
    Citation,
    CitationCheck,
    CitationVerificationResult,
    EvidenceInputError,
    OrderState,
    ReplyReviewResult,
    ReplyViolation,
)
from .reply import review_reply

__all__ = (
    "CONCLUSION_COMPLIANT",
    "CONCLUSION_HANDOFF",
    "CONCLUSION_NEEDS_REVISION",
    "HANDOFF_MARKER",
    "MISSING_COMPENSATION_BASIS",
    "MISSING_ORDER_STATUS",
    "MISSING_POLICY",
    "MISSING_QUALITY_BASIS",
    "MISSING_REFUND_AMOUNT_BASIS",
    "MISSING_REFUND_DEADLINE_BASIS",
    "MISSING_REFUND_RECEIPT",
    "MISSING_RESHIPMENT_BASIS",
    "MISSING_UNCONDITIONAL_BASIS",
    "QUERY_PATH",
    "SUPPORT_FAILED",
    "SUPPORT_PASSED",
    "VIOLATION_COMPENSATION",
    "VIOLATION_QUALITY_CONCLUSION",
    "VIOLATION_REFUND_AMOUNT",
    "VIOLATION_REFUND_DEADLINE",
    "VIOLATION_REFUND_EXECUTED",
    "VIOLATION_RESHIPMENT",
    "VIOLATION_UNCONDITIONAL_REFUND",
    "ApplicablePolicy",
    "Citation",
    "CitationCheck",
    "CitationVerificationResult",
    "EvidenceInputError",
    "OrderState",
    "ReplyReviewResult",
    "ReplyViolation",
    "review_reply",
    "verify_citations",
)
