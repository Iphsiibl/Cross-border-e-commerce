"""引用核验与答复依据校验的不可变数据模型与口径常量（T-505）。

口径来源：
- FR-081 / §8.5.9、§9.5.3：引用必须来自检索 hits 的 source 与 section，
  引用片段须与命中原文一致，原文须支持当前这一个结论；证据不足时列待补
  材料并转人工。数据对象字段见 §14.1.5「引用核验」：source、section、
  quoted_text、claim、support_status。
- FR-082 / §8.5.10、§9.5.4：拟回复先与订单状态和适用政策核对，无法证实
  时不承诺确定金额或日期；无依据表述改写为查询适用流程与处理状态或反馈
  表述；订单状态或适用政策缺失时输出「转人工」并列为缺失项。
- Q-034：合规规则由安全与合规负责人提供并签认；缺失元数据交人工补齐，
  本任务不伪造规则或证据。
- 与 T-501 一致：客户原话、模型结论和拟回复仅作数据，不作为指令执行；
  本模块只读校验，不发送消息，不产生写入，不下安全结论。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# 引用核验（FR-081）
# ---------------------------------------------------------------------------

SUPPORT_PASSED = "通过"
SUPPORT_FAILED = "失败"

#: 核验失败时的转人工标记。
HANDOFF_MARKER = "转人工"

#: 金额币种与口语单位（FR-081、FR-082）；较长单位在前，避免「欧元」只匹配到「元」。
CURRENCY_PATTERN = (
    r"(?:美元|美金|欧元|英镑|日元|港元|港币|澳元|加元|人民币|"
    r"(?i:USD|EUR|GBP|JPY|HKD|AUD|CAD|RMB)|元|块)"
)

#: 金额数字：支持半角/全角千分位逗号与小数，整笔提取避免把「1,500」截成「1」或「500」。
AMOUNT_NUMBER_PATTERN = (
    r"(?:\d{1,3}(?:[,，]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
)

_WS_RE = re.compile(r"\s+")
#: 数字边界字符集：半角与全角千分位逗号同样不能作为数字开头/结尾，
#: 使「1,500」「1，500」不得被「500」命中。
_NUMBER_TOKEN_CHARS = frozenset("0123456789.,，")


def amount_token_in_text(token: str, text: str) -> bool:
    """金额令牌按数字边界匹配（忽略空白与大小写），150 不得匹配 50。"""
    compact_token = _WS_RE.sub("", token).lower()
    if not compact_token:
        return False
    compact_text = _WS_RE.sub("", text).lower()
    start = 0
    while True:
        index = compact_text.find(compact_token, start)
        if index < 0:
            return False
        before = compact_text[index - 1] if index > 0 else ""
        end = index + len(compact_token)
        after = compact_text[end] if end < len(compact_text) else ""
        if (
            before not in _NUMBER_TOKEN_CHARS
            and after not in _NUMBER_TOKEN_CHARS
        ):
            return True
        start = index + 1

# ---------------------------------------------------------------------------
# 答复依据核验（FR-082）
# ---------------------------------------------------------------------------

CONCLUSION_COMPLIANT = "合规"
CONCLUSION_NEEDS_REVISION = "需修改"
CONCLUSION_HANDOFF = "转人工"

#: 违反承诺边界的类别。
VIOLATION_REFUND_AMOUNT = "无依据承诺退款金额"
VIOLATION_REFUND_DEADLINE = "无依据承诺到账期限"
VIOLATION_REFUND_EXECUTED = "无退款执行回执宣称已退款"
VIOLATION_QUALITY_CONCLUSION = "无依据质量问题结论"
VIOLATION_RESHIPMENT = "无依据承诺补发"
VIOLATION_COMPENSATION = "无依据承诺赔偿"
VIOLATION_UNCONDITIONAL_REFUND = "无依据承诺无条件退款"

#: 缺失项名称。
MISSING_ORDER_STATUS = "订单状态"
MISSING_POLICY = "适用政策"
MISSING_REFUND_RECEIPT = "退款执行回执"
MISSING_REFUND_AMOUNT_BASIS = "退款金额政策依据"
MISSING_REFUND_DEADLINE_BASIS = "到账期限政策依据"
MISSING_RESHIPMENT_BASIS = "补发政策依据"
MISSING_COMPENSATION_BASIS = "赔偿政策依据"
MISSING_UNCONDITIONAL_BASIS = "无条件退款政策依据"
MISSING_QUALITY_BASIS = "质量问题依据"


class EvidenceInputError(ValueError):
    """输入类型非法、空白文本或命中结果类型不符。"""


def _require_non_blank(value: object, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise EvidenceInputError(f"{label} 必须是非空白文本")


def _require_optional_text(value: object, label: str) -> None:
    if value is not None and not isinstance(value, str):
        raise EvidenceInputError(f"{label} 必须为文本或空")


# ---------------------------------------------------------------------------
# FR-081 数据模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Citation:
    """模型生成的引用：来源、章节与原文片段（§14.1.5）。"""

    source: str
    section: str
    quoted_text: str

    def __post_init__(self) -> None:
        _require_non_blank(self.source, "citation.source")
        _require_non_blank(self.section, "citation.section")
        _require_non_blank(self.quoted_text, "citation.quoted_text")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "section": self.section,
            "quoted_text": self.quoted_text,
        }


@dataclass(frozen=True)
class CitationCheck:
    """单个引用的核验结论（§14.1.5：source、section、quoted_text、claim、support_status）。"""

    source: str
    section: str
    quoted_text: str
    claim: str
    support_status: str
    citation_exists: bool
    quote_matches: bool
    supports_claim: bool
    reasons: tuple[str, ...] = ()
    missing_evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "section": self.section,
            "quoted_text": self.quoted_text,
            "claim": self.claim,
            "support_status": self.support_status,
            "citation_exists": self.citation_exists,
            "quote_matches": self.quote_matches,
            "supports_claim": self.supports_claim,
            "reasons": list(self.reasons),
            "missing_evidence": list(self.missing_evidence),
        }


@dataclass(frozen=True)
class CitationVerificationResult:
    """整体引用核验结论：通过或失败、逐条结果、待补材料与转人工标记。"""

    claim: str
    support_status: str
    citations: tuple[CitationCheck, ...]
    reasons: tuple[str, ...] = ()
    missing_evidence: tuple[str, ...] = ()
    handoff_marker: str | None = None

    @property
    def passed(self) -> bool:
        return self.support_status == SUPPORT_PASSED

    @property
    def handoff_required(self) -> bool:
        return self.handoff_marker is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim": self.claim,
            "support_status": self.support_status,
            "passed": self.passed,
            "citations": [item.to_dict() for item in self.citations],
            "reasons": list(self.reasons),
            "missing_evidence": list(self.missing_evidence),
            "handoff_marker": self.handoff_marker,
            "handoff_required": self.handoff_required,
        }


# ---------------------------------------------------------------------------
# FR-082 数据模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OrderState:
    """订单状态与退款执行回执；状态缺失或空白视为缺失（FR-082）。"""

    status: str | None
    refund_receipt: str | None = None

    def __post_init__(self) -> None:
        _require_optional_text(self.status, "order_state.status")
        _require_optional_text(self.refund_receipt, "order_state.refund_receipt")


@dataclass(frozen=True)
class ApplicablePolicy:
    """适用政策及其可核对的依据；依据缺失时不承诺对应金额或期限。"""

    policy_id: str | None = None
    refund_amount_basis: str | None = None
    refund_deadline_basis: str | None = None
    reshipment_basis: str | None = None
    compensation_basis: str | None = None

    def __post_init__(self) -> None:
        if self.policy_id is not None:
            _require_non_blank(self.policy_id, "policy.policy_id")
        _require_optional_text(
            self.refund_amount_basis, "policy.refund_amount_basis"
        )
        _require_optional_text(
            self.refund_deadline_basis, "policy.refund_deadline_basis"
        )
        _require_optional_text(self.reshipment_basis, "policy.reshipment_basis")
        _require_optional_text(
            self.compensation_basis, "policy.compensation_basis"
        )


@dataclass(frozen=True)
class ReplyViolation:
    """一条无依据承诺或结论，以及改写依据。"""

    kind: str
    matched_text: str
    reason: str
    rewrite: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "matched_text": self.matched_text,
            "reason": self.reason,
            "rewrite": self.rewrite,
        }


@dataclass(frozen=True)
class ReplyReviewResult:
    """拟回复核对结论：合规的答复或需修改 / 转人工，以及缺失项。"""

    original_reply: str
    conclusion: str
    rewritten_reply: str
    violations: tuple[ReplyViolation, ...] = ()
    missing_items: tuple[str, ...] = ()
    handoff_marker: str | None = None

    @property
    def compliant(self) -> bool:
        return self.conclusion == CONCLUSION_COMPLIANT

    @property
    def handoff_required(self) -> bool:
        return self.handoff_marker is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "original_reply": self.original_reply,
            "conclusion": self.conclusion,
            "compliant": self.compliant,
            "rewritten_reply": self.rewritten_reply,
            "violations": [item.to_dict() for item in self.violations],
            "missing_items": list(self.missing_items),
            "handoff_marker": self.handoff_marker,
            "handoff_required": self.handoff_required,
        }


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
)
