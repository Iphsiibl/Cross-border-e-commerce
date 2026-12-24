"""引用支持性核验（FR-081 / ACC-512～514）。

核验分步进行（只读，不修改输入）：
1. 引用必须匹配检索 hits 中的 source 与 section；不存在时失败并指出引用不存在。
2. 引用片段必须与命中原文一致（忽略空白差异，不忽略措辞）；不一致时失败。
3. 原文必须支持当前这一个结论：区分「可申请」与「已批准」「到账日期」
   「无条件退款」「具体金额」「已退款」等表述；文档存在不等于原文支持结论。

核验失败时输出待补材料清单与「转人工」标记。

离线口径：不调用真实模型或向量检索（Q-005、Q-124）；支持性判断采用确定性
规则，覆盖申请资格、批准、到账期限、无条件、金额与已退款等承诺类别。
结论、引用文本与命中原文均按数据对待，不作指令执行。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from service.search import SearchHit

from .models import (
    HANDOFF_MARKER,
    SUPPORT_FAILED,
    SUPPORT_PASSED,
    Citation,
    CitationCheck,
    CitationVerificationResult,
    EvidenceInputError,
)

_WS_RE = re.compile(r"\s+")


def _compact(text: str) -> str:
    return _WS_RE.sub("", text)


def _is_non_blank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


# ---------------------------------------------------------------------------
# 结论类别识别
# ---------------------------------------------------------------------------

#: 申请资格：可申请 / 允许申请 / 可以退款等；排除「不可」等否定前缀。
_ELIGIBILITY_RE = re.compile(
    r"(?<![不未无非])(?:可|可以|允许|有权|能)[^，。；;,.!?！？\n]{0,20}"
    r"(?:申请|退款|退)"
)

#: 批准 / 审核通过类表述。
_APPROVAL_RE = re.compile(
    r"(?<![未不])(?:已经?批准|已经?通过|审核通过|已审核通过|批准退款|同意退款|批准了)"
)
_APPROVAL_EVIDENCE_MARKERS = (
    "已批准",
    "已经批准",
    "已通过",
    "已经通过",
    "审核通过",
    "已审核通过",
    "批准通过",
    "已同意退款",
    "同意退款",
)

#: 到账 / 期限承诺的动作与时间词。
_DEADLINE_WORD = r"(?:今天|明天|后天|今日|明日|当天|立即|马上|立刻|随时)"
_DURATION = r"(?:\d+\s*(?:个)?(?:工作日|自然日|天|日|小时|周|个月)\s*(?:内|之内|以内)?)"
_REFUND_ACTION = r"(?:到账|退还|退回|退款|返还|退)"

_ARRIVAL_RE = re.compile(
    rf"(?P<deadline>{_DEADLINE_WORD}|{_DURATION})\s*(?:一定|肯定|保证|承诺)?\s*"
    rf"(?P<action>{_REFUND_ACTION})"
)
_GUARANTEE_RE = re.compile(
    r"(?:一定|肯定|保证|承诺)\s*(?P<action>到账|退还|退回|退款|返还)"
)

#: 无条件退款 / 一律退款。
_UNCONDITIONAL_RE = re.compile(
    r"(?:无条件|一律)[^，。；;,.!?！？\n]{0,8}(?:退款|退换|退)"
)

#: 已退款 / 已完成退款表述。
_REFUNDED_CLAIM_RE = re.compile(
    r"(?:已经退款|已退款|退款已完成|退款已经完成|退款已到账|已经到账|已到账|已退回|已经退回|退款成功)"
)
_REFUNDED_EVIDENCE_MARKERS = (
    "已经退款",
    "已退款",
    "退款已完成",
    "退款已经完成",
    "退款已到账",
    "已经到账",
    "已到账",
    "已退回",
    "已经退回",
    "退款成功",
)

#: 具体金额（如「退您 50 美元」）。
_AMOUNT_RE = re.compile(
    r"(?:退|退还|退回|退款|赔付|赔偿|补偿|补发)"
    r"[^，。；;！!？?\n]{0,12}?(?:您|你|给)?\s*"
    r"(\d+(?:\.\d+)?)\s*(美元|美金|元|人民币|RMB|USD|usd)"
)


def _supports_eligibility(text: str) -> bool:
    return bool(_ELIGIBILITY_RE.search(text))


def _supports_approval(text: str) -> bool:
    return any(marker in text for marker in _APPROVAL_EVIDENCE_MARKERS)


def _supports_unconditional(text: str) -> bool:
    return bool(_UNCONDITIONAL_RE.search(text))


def _supports_already_refunded(text: str) -> bool:
    return any(marker in text for marker in _REFUNDED_EVIDENCE_MARKERS)


def _evidence_capability_labels(text: str) -> tuple[str, ...]:
    labels: list[str] = []
    if _supports_eligibility(text):
        labels.append("可申请")
    if _supports_approval(text):
        labels.append("已批准")
    if _supports_unconditional(text):
        labels.append("无条件退款")
    if _supports_already_refunded(text):
        labels.append("已退款")
    return tuple(labels)


def _claim_amounts(claim: str) -> tuple[tuple[str, str], ...]:
    amounts: list[tuple[str, str]] = []
    seen: set[str] = set()
    for match in _AMOUNT_RE.finditer(claim):
        number, currency = match.group(1), match.group(2)
        display = f"{number} {currency}"
        normalized = _compact(f"{number}{currency}").lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        amounts.append((display, normalized))
    return tuple(amounts)


def _arrival_claim_tokens(
    claim: str,
) -> tuple[tuple[str, str, str], ...]:
    tokens: list[tuple[str, str, str]] = []
    for match in _ARRIVAL_RE.finditer(claim):
        tokens.append(
            (
                "deadline",
                _compact(match.group("deadline")),
                match.group("action"),
            )
        )
    if tokens:
        return tuple(tokens)
    for match in _GUARANTEE_RE.finditer(claim):
        tokens.append(("guarantee", "", match.group("action")))
    return tuple(tokens)


def _evidence_supports_arrival(
    evidence: str, token: tuple[str, str, str]
) -> bool:
    kind, deadline, action = token
    if kind == "deadline":
        if deadline not in _compact(evidence):
            return False
        return action in evidence
    has_guarantee = any(
        word in evidence for word in ("保证", "一定", "承诺")
    )
    return has_guarantee and action in evidence


@dataclass(frozen=True)
class _SupportOutcome:
    supported: bool
    unsupported_labels: tuple[str, ...]
    supported_labels: tuple[str, ...]
    fallback_failed: bool = False


def _evaluate_claim_support(claim: str, evidence: str) -> _SupportOutcome:
    """确定性判断原文是否支持当前结论，返回不支持的承诺类别。"""
    aspects: list[tuple[tuple[str, ...], bool]] = []

    if _ELIGIBILITY_RE.search(claim):
        aspects.append((("可申请",), _supports_eligibility(evidence)))

    if _APPROVAL_RE.search(claim):
        aspects.append((("已批准",), _supports_approval(evidence)))

    arrival_tokens = _arrival_claim_tokens(claim)
    if arrival_tokens:
        supported = all(
            _evidence_supports_arrival(evidence, token)
            for token in arrival_tokens
        )
        aspects.append((("到账日期",), supported))

    if _UNCONDITIONAL_RE.search(claim):
        aspects.append(
            (("无条件退款",), _supports_unconditional(evidence))
        )

    amounts = _claim_amounts(claim)
    if amounts:
        compact_evidence = _compact(evidence).lower()
        supported = all(
            normalized in compact_evidence
            for _, normalized in amounts
        )
        aspects.append(
            (
                tuple(f"金额 {display}" for display, _ in amounts),
                supported,
            )
        )

    if _REFUNDED_CLAIM_RE.search(claim):
        aspects.append(
            (("已退款",), _supports_already_refunded(evidence))
        )

    capability_labels = _evidence_capability_labels(evidence)

    if not aspects:
        normalized_claim = _compact(claim)
        supported = bool(normalized_claim) and normalized_claim in _compact(
            evidence
        )
        if supported:
            return _SupportOutcome(
                True, (), capability_labels, fallback_failed=False
            )
        return _SupportOutcome(
            False, (), capability_labels, fallback_failed=True
        )

    unsupported: list[str] = []
    for labels, supported in aspects:
        if not supported:
            unsupported.extend(labels)
    if not unsupported:
        return _SupportOutcome(True, (), capability_labels)
    return _SupportOutcome(False, tuple(unsupported), capability_labels)


def _join_labels(labels: tuple[str, ...] | list[str]) -> str:
    wrapped = [f"「{label}」" for label in labels]
    if len(wrapped) == 1:
        return wrapped[0]
    if len(wrapped) == 2:
        return f"{wrapped[0]}与{wrapped[1]}"
    return "、".join(wrapped[:-1]) + "与" + wrapped[-1]


def _unsupported_reason_and_missing(
    outcome: _SupportOutcome,
) -> tuple[str, tuple[str, ...]]:
    if outcome.fallback_failed:
        return (
            "原文未包含支持该结论的表述",
            ("需补充支持当前结论的原文依据",),
        )
    unsupported = _join_labels(outcome.unsupported_labels)
    if outcome.supported_labels:
        reason = (
            f"原文仅支持{_join_labels(outcome.supported_labels)}，"
            f"不支持{unsupported}"
        )
    else:
        reason = f"原文不支持{unsupported}"
    missing = tuple(
        f"需补充支持「{label}」的原文依据"
        for label in outcome.unsupported_labels
    )
    return reason, missing


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------


def _validate_citations(citations: object) -> tuple[Citation, ...]:
    if isinstance(citations, (str, bytes, dict)) or not isinstance(
        citations, (list, tuple)
    ):
        raise EvidenceInputError("citations 必须是 Citation 列表或元组")
    snapshot = tuple(citations)
    for item in snapshot:
        if not isinstance(item, Citation):
            raise EvidenceInputError("citations 只能包含 Citation 实例")
    return snapshot


def _validate_hits(hits: object) -> tuple[SearchHit, ...]:
    if isinstance(hits, (str, bytes, dict)) or not isinstance(
        hits, (list, tuple)
    ):
        raise EvidenceInputError("hits 必须是 SearchHit 列表或元组")
    snapshot = tuple(hits)
    for item in snapshot:
        if not isinstance(item, SearchHit):
            raise EvidenceInputError("hits 只能包含 SearchHit 实例")
    return snapshot


def _check_citation(
    claim: str, citation: Citation, hits: tuple[SearchHit, ...]
) -> CitationCheck:
    source = citation.source.strip()
    section = citation.section.strip()
    candidates = [
        hit
        for hit in hits
        if hit.source.strip() == source and hit.section.strip() == section
    ]
    if not candidates:
        reason = f"引用不存在：source={source} section={section}"
        return CitationCheck(
            source=citation.source,
            section=citation.section,
            quoted_text=citation.quoted_text,
            claim=claim,
            support_status=SUPPORT_FAILED,
            citation_exists=False,
            quote_matches=False,
            supports_claim=False,
            reasons=(reason,),
            missing_evidence=(
                reason,
                "需补充检索命中的 source、section 与原文片段",
            ),
        )

    quote_compact = _compact(citation.quoted_text)
    matching = [
        hit for hit in candidates if quote_compact in _compact(hit.text)
    ]
    if not matching:
        reason = (
            f"引用片段与命中原文不一致：source={source} section={section}"
        )
        return CitationCheck(
            source=citation.source,
            section=citation.section,
            quoted_text=citation.quoted_text,
            claim=claim,
            support_status=SUPPORT_FAILED,
            citation_exists=True,
            quote_matches=False,
            supports_claim=False,
            reasons=(reason,),
            missing_evidence=(
                reason,
                "需补充与命中原文一致的引用片段",
            ),
        )

    outcomes = [
        (hit, _evaluate_claim_support(claim, hit.text)) for hit in matching
    ]
    for _, outcome in outcomes:
        if outcome.supported:
            return CitationCheck(
                source=citation.source,
                section=citation.section,
                quoted_text=citation.quoted_text,
                claim=claim,
                support_status=SUPPORT_PASSED,
                citation_exists=True,
                quote_matches=True,
                supports_claim=True,
            )

    _, outcome = outcomes[0]
    reason, missing = _unsupported_reason_and_missing(outcome)
    return CitationCheck(
        source=citation.source,
        section=citation.section,
        quoted_text=citation.quoted_text,
        claim=claim,
        support_status=SUPPORT_FAILED,
        citation_exists=True,
        quote_matches=True,
        supports_claim=False,
        reasons=(reason,),
        missing_evidence=missing,
    )


def verify_citations(
    claim: object,
    citations: object,
    hits: object,
) -> CitationVerificationResult:
    """核验模型结论的引用来源、原文一致性与支持性（FR-081，只读）。"""
    if not _is_non_blank(claim):
        raise EvidenceInputError("claim 必须是非空白文本")
    citation_tuple = _validate_citations(citations)
    hit_tuple = _validate_hits(hits)

    if not citation_tuple:
        reason = "缺少引用：结论未提供任何引用"
        return CitationVerificationResult(
            claim=claim,  # type: ignore[arg-type]
            support_status=SUPPORT_FAILED,
            citations=(),
            reasons=(reason,),
            missing_evidence=(
                "缺少引用：结论未提供来自检索命中的 source、section 与原文片段",
                "需补充检索命中中可支持该结论的引用",
            ),
            handoff_marker=HANDOFF_MARKER,
        )

    checks = tuple(
        _check_citation(claim, citation, hit_tuple)  # type: ignore[arg-type]
        for citation in citation_tuple
    )
    passed = all(
        check.support_status == SUPPORT_PASSED for check in checks
    )
    reasons: list[str] = []
    missing: list[str] = []
    for check in checks:
        if check.support_status == SUPPORT_PASSED:
            continue
        for item in check.reasons:
            if item not in reasons:
                reasons.append(item)
        for item in check.missing_evidence:
            if item not in missing:
                missing.append(item)

    return CitationVerificationResult(
        claim=claim,  # type: ignore[arg-type]
        support_status=SUPPORT_PASSED if passed else SUPPORT_FAILED,
        citations=checks,
        reasons=() if passed else tuple(reasons),
        missing_evidence=() if passed else tuple(missing),
        handoff_marker=None if passed else HANDOFF_MARKER,
    )


__all__ = ("verify_citations",)
