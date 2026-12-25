"""引用支持性核验（FR-081 / ACC-512～514）。

核验分步进行（只读，不修改输入）：
1. 引用必须匹配检索 hits 中的 source 与 section；不存在时失败并指出引用不存在。
2. 引用片段必须与命中原文一致（忽略空白差异，不忽略措辞）；不一致时失败。
3. 原文必须支持当前这一个结论：按对象、状态、否定、条件、金额上限与期限
   逐项结构化核对；文档存在不等于原文支持结论。

核验失败时输出待补材料清单与「转人工」标记。

离线口径：不调用真实模型或向量检索（Q-005、Q-124）；支持性判断采用确定性
结构化规则，覆盖申请资格、批准阶段、到账、无条件、金额对象与上限、
已退款/未到账组合等承诺类别。结论、引用文本与命中原文均按数据对待，
不作指令执行。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from service.search import SearchHit

from .analysis import (
    AmountMention,
    amounts_equivalent,
    categories_compatible,
    clause_around,
    compact,
    extract_amounts_from_text,
    find_approval_hits,
    find_arrived_hits,
    find_refunded_hits,
    find_time_mentions,
    reply_clauses,
    time_supported_by_basis,
    find_unconditional_hits,
    has_condition,
    has_non_arrival,
    is_non_blank,
    negation_governs,
)
from .models import (
    HANDOFF_MARKER,
    SUPPORT_FAILED,
    SUPPORT_PASSED,
    Citation,
    CitationCheck,
    CitationVerificationResult,
    EvidenceInputError,
)


# ---------------------------------------------------------------------------
# 申请资格（对象区分）
# ---------------------------------------------------------------------------

_ELIGIBILITY_TRIGGER_RE = re.compile(
    r"(?<![不未无非])(?:可以|可|允许|有权|能|支持)"
)
_ELIGIBILITY_CONTEXT_RE = re.compile(r"[^，。；;,.!?！？\n]{0,20}")
_ELIGIBILITY_VERBS = ("申请", "退款", "退货", "换货", "退换", "办理", "提出")
_ELIGIBILITY_NEG_TAIL_RE = re.compile(
    r"(?:不|未|无|没|非|无法|不能|不得|不可|并未|尚未|没有|并非|不是|"
    r"不允许|不准)(?:太|很|能|可|会|得|再)?$"
)


def _eligibility_windows(text: str) -> tuple[str, ...]:
    windows: list[str] = []
    # 禁止拒绝合资格申请，仅能推导申请资格。
    text = re.sub(r"(?<![未不])(?:不得|不允许|禁止)拒绝(?=符合条件的)", "支持", text)
    for trigger in _ELIGIBILITY_TRIGGER_RE.finditer(text):
        prefix = compact(text[: trigger.start()])
        if _ELIGIBILITY_NEG_TAIL_RE.search(prefix):
            continue
        tail = text[trigger.end() :]
        subject = re.search(rf"({_OBJECT})(?:也|均|都)?$", prefix)
        if subject and tail.lstrip().startswith(("申请", "办理")):
            windows.append(subject[1])
        context = _ELIGIBILITY_CONTEXT_RE.match(tail)
        window = context.group(0) if context is not None else ""
        window = re.split(
            rf"但|而非|查询|查看|咨询|了解|{_DENIAL}", window
        )[0]
        if any(verb in window for verb in _ELIGIBILITY_VERBS):
            windows.append(window)
    return tuple(windows)


_DENIAL = r"(?:不(?:再|予|可|能|得|允许|受理|支持|提供|接受|办理)|禁止|拒绝|无法|未开放)"
_OBJECT = r"(?:退换货?|退货|换货|退款)"


def _denied_objects(text: str) -> set[str]:
    denied: set[str] = set()
    for match in re.finditer(
        rf"{_DENIAL}(?:以|再|办理|申请|支持|提供|受理)*({_OBJECT})|"
        rf"({_OBJECT})(?:申请)?(?:暂时|暂|均|也)?{_DENIAL}", text
    ):
        token = match[1] or match[2]
        if token.startswith("退换"):
            denied.update(("退货", "换货", "退款"))
        else:
            denied.add(token)
    return denied


def _supports_eligibility(text: str) -> bool:
    return bool(_eligibility_windows(text))


def _eligibility_objects(
    text: str, *, all_compound_objects: bool = False
) -> tuple[str, ...]:
    """主张退换须证明退货和换货。政策中的退换还可作为退款申请依据。"""
    objects: list[str] = []
    for window in _eligibility_windows(text):
        phrase = compact(window)
        previous_end = None
        for match in re.finditer(_OBJECT, phrase):
            if previous_end is not None and not re.fullmatch(
                r"(?:或是|或者|以及|并且|同时|也|和|与|及|或|、|并|且)+(?:申请|办理)?",
                phrase[previous_end:match.start()],
            ):
                break
            if re.match(r"(?:需|须|待|另议|流程|进度|是否|政策)", phrase[match.end():]):
                break
            previous_end = match.end()
            token = match[0]
            if token.startswith("退换"):
                items = ("退货", "换货", "退款") if all_compound_objects else ("退货", "换货")
            else:
                items = (token,)
            for item in items:
                if item not in objects:
                    objects.append(item)
    if all_compound_objects:
        denied = _denied_objects(compact(text))
        objects = [item for item in objects if item not in denied]
    return tuple(objects)


# ---------------------------------------------------------------------------
# 到账期限主张（旧口径保留，证据侧改为结构化否定核对）
# ---------------------------------------------------------------------------

_DEADLINE_WORD = (
    r"(?:今天|明天|后天|今日|明日|当天|次日|当日|即日|隔日|"
    r"立即|马上|立刻|随时)"
)
_DURATION = r"(?:\d+\s*(?:个)?(?:工作日|自然日|天|日|小时|周|个月)\s*(?:内|之内|以内)?)"
_REFUND_ACTION = r"(?:到账|退还|退回|退款|返还|退(?!货))"

_ARRIVAL_RE = re.compile(
    rf"(?P<deadline>{_DEADLINE_WORD}|{_DURATION})\s*(?:一定|肯定|保证|承诺)?\s*"
    rf"(?P<action>{_REFUND_ACTION})"
)
_GUARANTEE_RE = re.compile(
    r"(?:一定|肯定|保证|承诺)\s*(?P<action>到账|退还|退回|退款|返还)"
)


def _arrival_claim_tokens(
    claim: str,
) -> tuple[tuple[str, str, str], ...]:
    tokens: list[tuple[str, str, str]] = []
    for match in _ARRIVAL_RE.finditer(claim):
        tokens.append(
            (
                "deadline",
                compact(match.group("deadline")),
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
        prefix, after, _ = clause_around(
            evidence, match.start(), match.end()
        )
        if has_condition(prefix):
            continue
        if negation_governs(prefix, after):
            continue
        if kind == "deadline":
            if after.startswith(("申请", "流程", "进度", "政策")):
                continue
            if re.search(r"(?<!\d)" + re.escape(deadline), compact(prefix)):
                return True
        elif any(
            word in prefix for word in ("保证", "一定", "承诺", "肯定")
        ):
            return True
    return False


_CONDITION_FACT = re.compile(r"(?:已|未)(?:拆封|使用|签收|发货|过期)|商品完好")
_OTHER_OBJECT = re.compile(r"补发|换货|补偿|赔偿|赔付")


def _refund_context(text: str) -> str:
    return "，".join(
        part for part in reply_clauses(text)
        if not _OTHER_OBJECT.search(part) or "退款" in part
    )


# ---------------------------------------------------------------------------
# 分项核对
# ---------------------------------------------------------------------------


def _evidence_capability_labels(text: str) -> tuple[str, ...]:
    labels: list[str] = []
    if _supports_eligibility(text):
        objects = _eligibility_objects(text, all_compound_objects=True)
        if "退款" in objects or not objects:
            labels.append("可申请")
        if "退货" in objects:
            labels.append("可申请退货")
        if "换货" in objects:
            labels.append("可申请换货")
    if find_approval_hits(text):
        labels.append("已批准")
    if find_unconditional_hits(text):
        labels.append("无条件退款")
    if find_refunded_hits(text):
        labels.append("已退款")
    return tuple(labels)


def _dedupe_amounts(
    amounts: tuple[AmountMention, ...],
) -> tuple[AmountMention, ...]:
    result: list[AmountMention] = []
    seen: set[tuple[str, str, str | None]] = set()
    for amount in amounts:
        key = (
            amount.number_canon,
            amount.currency_canon,
            amount.category,
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(amount)
    return tuple(result)


def _evidence_supports_amount(
    claim_amount: AmountMention,
    evidence_amounts: tuple[AmountMention, ...],
) -> bool:
    for candidate in evidence_amounts:
        if not candidate.definite:
            continue
        if not amounts_equivalent(claim_amount, candidate):
            continue
        if not categories_compatible(
            claim_amount.category, candidate.category
        ):
            continue
        return True
    return False


def _evaluate_claim_support(claim: str, evidence: str) -> "_SupportOutcome":
    """确定性结构化分项判断原文是否支持当前结论，返回不支持项。"""
    aspects: list[tuple[tuple[str, ...], bool]] = []
    supported_labels = _evidence_capability_labels(evidence)

    claim_unconditional = bool(find_unconditional_hits(claim))

    if _supports_eligibility(claim) and not claim_unconditional:
        for fact in _CONDITION_FACT.findall(claim):
            aspects.append(((fact,), fact in evidence))
        for time in find_time_mentions(claim):
            aspects.append((("申请期限",), time_supported_by_basis(
                time, find_time_mentions(evidence)
            )))
        claim_objects = _eligibility_objects(claim)
        if claim_objects:
            evidence_objects = _eligibility_objects(
                evidence, all_compound_objects=True
            )
            for item in claim_objects:
                aspects.append(((f"可申请{item}",), item in evidence_objects))
        else:
            aspects.append(
                (("可申请",), _supports_eligibility(evidence))
            )

    for action in re.findall(r"已经?(补发|重发|赔付|赔偿|补偿|换货)", claim):
        executed = re.compile(r"已经?" + action)
        supported = any(
            not has_condition(part) and not negation_governs(part[:m.start()])
            for part in reply_clauses(evidence)
            for m in executed.finditer(part)
        )
        aspects.append(((f"已{action}",), supported))

    refund_evidence = _refund_context(evidence)
    for clause in reply_clauses(claim):
        if find_approval_hits(clause):
            other = _OTHER_OBJECT.search(clause)
            candidates = (
                [part for part in reply_clauses(evidence) if other[0] in part]
                if other else [refund_evidence]
            )
            aspects.append((("已批准",), any(find_approval_hits(p) for p in candidates)))

    arrival_tokens = _arrival_claim_tokens(claim)
    if arrival_tokens:
        supported = all(
            _evidence_supports_arrival(evidence, token)
            for token in arrival_tokens
        )
        aspects.append((("到账日期",), supported))

    if claim_unconditional:
        aspects.append(
            (("无条件退款",), bool(find_unconditional_hits(evidence)))
        )

    claim_amounts = _dedupe_amounts(extract_amounts_from_text(claim))
    if claim_amounts:
        evidence_amounts = extract_amounts_from_text(evidence)
        supported = all(
            _evidence_supports_amount(amount, evidence_amounts)
            for amount in claim_amounts
        )
        aspects.append(
            (
                tuple(f"金额 {amount.display}" for amount in claim_amounts),
                supported,
            )
        )

    claim_refunded = bool(find_refunded_hits(claim))
    claim_arrived = bool(find_arrived_hits(claim))
    if claim_arrived:
        aspects.append((("已到账",), bool(find_arrived_hits(refund_evidence))))
    if claim_refunded:
        incomplete = re.search(
            r"退款(?:流程|手续|操作|款项)?(?:尚未|未|没有|还没)(?:完成|办结|成功|执行)|"
            r"(?:尚未|未|没有|还没)(?:完成|办理|执行)?退款", refund_evidence
        )
        aspects.append((("已退款",), bool(find_refunded_hits(refund_evidence)) and not incomplete))
    if has_non_arrival(claim):
        aspects.append(
            (("未到账",), has_non_arrival(evidence))
        )

    if not aspects:
        normalized_claim = compact(claim)
        supported = bool(normalized_claim) and normalized_claim in compact(
            evidence
        )
        if supported:
            return _SupportOutcome(
                True, (), supported_labels, fallback_failed=False
            )
        return _SupportOutcome(
            False, (), supported_labels, fallback_failed=True
        )

    unsupported: list[str] = []
    for labels, is_supported in aspects:
        if not is_supported:
            unsupported.extend(labels)
    if not unsupported:
        return _SupportOutcome(True, (), supported_labels)
    return _SupportOutcome(False, tuple(unsupported), supported_labels)


@dataclass(frozen=True)
class _SupportOutcome:
    """单条结论的支持性判断结果（不可变，仅内部使用）。"""

    supported: bool
    unsupported_labels: tuple[str, ...]
    supported_labels: tuple[str, ...]
    fallback_failed: bool = False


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
# 输入校验与公开接口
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

    quote_compact = compact(citation.quoted_text)
    matching = [
        hit for hit in candidates if quote_compact in compact(hit.text)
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
    if not is_non_blank(claim):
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
