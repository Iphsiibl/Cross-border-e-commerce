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
    AMOUNT_NUMBER_PATTERN,
    CURRENCY_PATTERN,
    HANDOFF_MARKER,
    SUPPORT_FAILED,
    SUPPORT_PASSED,
    Citation,
    CitationCheck,
    CitationVerificationResult,
    EvidenceInputError,
    amount_token_in_text,
)

_WS_RE = re.compile(r"\s+")
_CLAUSE_BREAK_RE = re.compile(r"[，,。；;：:！!？?\n]")

#: 只作定语的否定短语：否定词修饰的是其后的商品/订单状态，不否定更后面的
#: 资格、批准、退款等承诺标记（如「未拆封商品可申请退货」「未发货订单已退款」）。
_ATTRIBUTIVE_NEGATION_RE = re.compile(
    r"(?:"
    r"未确认收货|无质量问题|不符合条件|未收到货|无需退货|无需审核|"
    r"未拆封|未开封|未使用|未发货|未收货|无理由|不想要(?:了)?"
    r")"
)

#: 否定词本身；在剔除只作定语的短语后，同分句窗口内出现即判为否定。
_NEGATION_TOKEN_RE = re.compile(r"(?:不|未|无|非|没|勿|拒绝|否认)")


def _compact(text: str) -> str:
    return _WS_RE.sub("", text)


def _is_non_blank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_negated_before(text: str, start: int, *, window: int = 16) -> bool:
    """否定窗口判定：同分句内否定词在标记前若干字内即判否定。

    否定词与标记之间允许夹少量修饰词或动词（如「订单未经审核通过」
    「未收到已退款通知」），但只作定语的否定短语先剔除，避免误杀
    「未拆封商品可申请退货」等正向表述。
    """
    prefix = text[max(0, start - window) : start]
    local_prefix = _CLAUSE_BREAK_RE.split(prefix)[-1]
    stripped = _ATTRIBUTIVE_NEGATION_RE.sub("", _compact(local_prefix))
    return bool(_NEGATION_TOKEN_RE.search(stripped))


def _has_positive_marker(text: str, markers: tuple[str, ...]) -> bool:
    for marker in markers:
        search_from = 0
        while True:
            index = text.find(marker, search_from)
            if index < 0:
                break
            if not _is_negated_before(text, index):
                return True
            search_from = index + 1
    return False


def _has_non_negated_match(
    pattern: re.Pattern[str], text: str
) -> bool:
    return any(
        not _is_negated_before(text, match.start())
        for match in pattern.finditer(text)
    )


# ---------------------------------------------------------------------------
# 结论类别识别
# ---------------------------------------------------------------------------

#: 申请资格触发词；排除「不可」等否定前缀及否定分句。
_ELIGIBILITY_TRIGGER_RE = re.compile(
    r"(?<![不未无非])(?:可以|可|允许|有权|能)"
)
_ELIGIBILITY_CONTEXT_RE = re.compile(r"[^，。；;,.!?！？\n]{0,20}")
_ELIGIBILITY_VERBS = ("申请", "退款", "退货", "办理", "提出")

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
_REFUND_ACTION = r"(?:到账|退还|退回|退款|返还|退(?!货))"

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

#: 具体金额（如「退您 50 美元」「退您 50 块」「50 欧元」）。
_AMOUNT_RE = re.compile(
    r"(?:退|退还|退回|退款|赔付|赔偿|补偿|补发)"
    r"[^，。；;！!？?\n]{0,12}?(?:您|你|给)?\s*"
    rf"({AMOUNT_NUMBER_PATTERN})\s*({CURRENCY_PATTERN})"
)


def _eligibility_windows(text: str) -> tuple[str, ...]:
    windows: list[str] = []
    for trigger in _ELIGIBILITY_TRIGGER_RE.finditer(text):
        if _is_negated_before(text, trigger.start()):
            continue
        tail = text[trigger.end() :]
        context = _ELIGIBILITY_CONTEXT_RE.match(tail)
        window = context.group(0) if context is not None else ""
        if any(verb in window for verb in _ELIGIBILITY_VERBS):
            windows.append(window)
    return tuple(windows)


def _supports_eligibility(text: str) -> bool:
    return bool(_eligibility_windows(text))


def _eligibility_objects(text: str) -> tuple[str, ...]:
    """返回文本中可申请的对象（退货 / 退款 / 换货）。

    退换货 / 退换同时覆盖退货与退款；单独的「换货」只覆盖换货，避免
    「允许申请退款」被泛化成支持「可申请换货」。
    """
    objects: list[str] = []
    for window in _eligibility_windows(text):
        if "退换货" in window or "退换" in window:
            for item in ("退货", "退款"):
                if item not in objects:
                    objects.append(item)
        if "退货" in window and "退货" not in objects:
            objects.append("退货")
        if "退款" in window and "退款" not in objects:
            objects.append("退款")
        if (
            "换货" in window
            and "退换" not in window
            and "换货" not in objects
        ):
            objects.append("换货")
    return tuple(objects)


def _supports_approval(text: str) -> bool:
    return _has_positive_marker(text, _APPROVAL_EVIDENCE_MARKERS)


def _supports_unconditional(text: str) -> bool:
    return _has_non_negated_match(_UNCONDITIONAL_RE, text)


def _supports_already_refunded(text: str) -> bool:
    return _has_positive_marker(text, _REFUNDED_EVIDENCE_MARKERS)


def _evidence_capability_labels(text: str) -> tuple[str, ...]:
    labels: list[str] = []
    if _supports_eligibility(text):
        objects = _eligibility_objects(text)
        if "退款" in objects or not objects:
            labels.append("可申请")
        if "退货" in objects:
            labels.append("可申请退货")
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
    for match in re.finditer(re.escape(action), evidence):
        if _is_negated_before(evidence, match.start()):
            continue
        local_prefix = _CLAUSE_BREAK_RE.split(evidence[: match.start()])[-1]
        if kind == "deadline":
            if deadline in _compact(local_prefix):
                return True
        elif any(
            word in local_prefix for word in ("保证", "一定", "承诺")
        ):
            return True
    return False


@dataclass(frozen=True)
class _SupportOutcome:
    supported: bool
    unsupported_labels: tuple[str, ...]
    supported_labels: tuple[str, ...]
    fallback_failed: bool = False


def _evaluate_claim_support(claim: str, evidence: str) -> _SupportOutcome:
    """确定性判断原文是否支持当前结论，返回不支持的承诺类别。"""
    aspects: list[tuple[tuple[str, ...], bool]] = []

    if _supports_eligibility(claim):
        claim_objects = _eligibility_objects(claim)
        if claim_objects:
            evidence_objects = _eligibility_objects(evidence)
            supported = all(
                item in evidence_objects for item in claim_objects
            )
            labels = tuple(f"可申请{item}" for item in claim_objects)
            aspects.append((labels, supported))
        else:
            aspects.append((("可申请",), _supports_eligibility(evidence)))

    if _has_non_negated_match(_APPROVAL_RE, claim):
        aspects.append((("已批准",), _supports_approval(evidence)))

    arrival_tokens = _arrival_claim_tokens(claim)
    if arrival_tokens:
        supported = all(
            _evidence_supports_arrival(evidence, token)
            for token in arrival_tokens
        )
        aspects.append((("到账日期",), supported))

    if _has_non_negated_match(_UNCONDITIONAL_RE, claim):
        aspects.append(
            (("无条件退款",), _supports_unconditional(evidence))
        )

    amounts = _claim_amounts(claim)
    if amounts:
        supported = all(
            amount_token_in_text(normalized, evidence)
            for _, normalized in amounts
        )
        aspects.append(
            (
                tuple(f"金额 {display}" for display, _ in amounts),
                supported,
            )
        )

    if _has_positive_marker(claim, _REFUNDED_EVIDENCE_MARKERS):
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
