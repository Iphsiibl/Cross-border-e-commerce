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
#: 分句边界：含括号与顿号，用于到账期限的局部前缀定位。
_CLAUSE_BREAK_RE = re.compile(r"[，,。；;：:！!？?\n（）()、]")
#: 否定作用域的断句边界：顿号与括号属于列举结构，不切断否定框架
#: （如「未收到平台财务（含客服团队）的审核通过通知」）。
_NEGATION_BREAK_RE = re.compile(r"[，,。；;：:！!？?\n]")

#: 否定词（长词在前，避免「没有」只匹配到「没」）。
_NEGATION_TOKEN = (
    r"(?:尚未|从未|并未|并不|不曾|未曾|并非|不是|没有|不能|不得|无法|"
    r"否认|拒绝|暂未|未|不|无|非|没|勿)"
)

#: 直接否定后可紧接的修饰副词、助词与补足语（不跨「的」或动词宾语）。
_DIRECT_NEGATION_MODIFIERS = (
    r"(?:最终|正式|明确|完全|再次|实际|真正|全部|逐项|书面|统一|全面|整体|"
    r"已经|曾|均|都|也|仍|还|被|由|予|给予|予以|获得|得到|能|可|会|得|再)"
)
#: 直接否定：否定词位于标记前，可夹副词、被动/处置助词或「获得／得到」。
_DIRECT_NEGATION_TAIL_RE = re.compile(
    rf"{_NEGATION_TOKEN}(?:{_DIRECT_NEGATION_MODIFIERS})*$"
)

#: 否定框架：否定词 + 可选助词 + 管辖标记谓词的动词（收到、核实、显示等）。
_FRAME_SCOPE_VERBS = (
    r"(?:收到|查询到|查到|显示|核实|确认|查明|证实|标明|标注|明确|"
    r"说明|表示|支持|允许|同意|接受|认可|批准|通过|获得|获|经|"
    r"满足|符合|达到|实现|提供|给出|发现|看到|找到|记录|登记|"
    r"发出|发送|告知|通知|申请|办理|得到|"
    r"认为|承认|说|提到|提及|写明|记载|提示|展示|注明|载明|"
    r"列出|体现|证明|指出|声称|宣称)"
)
_NEGATION_FRAME_RE = re.compile(
    rf"{_NEGATION_TOKEN}(?:能|可|得|会|已经|曾|再)?{_FRAME_SCOPE_VERBS}"
)

#: 否定框架动词后、标记前允许出现的限定成分；或「…的」定语结构后的
#: 限定成分（如「未收到任何来自平台财务与客服团队的审核通过通知」）。
_FRAME_TAIL_RE = re.compile(
    r"^(?:最终|正式|明确|任何|完全|再次|实际|真正)*$"
)

#: 条件/时间从句尾（「未收到货时已退款」「未确认收货前已退款」中的假设
#: 或时间限定，不构成对主句标记的否定）。
_CLAUSE_CONNECTOR_TAIL_RE = re.compile(
    r"(?:时|前|后|之前|之后|以前|以后|时候|就|也|但|可|即|才|便|则)$"
)


def _compact(text: str) -> str:
    return _WS_RE.sub("", text)


def _is_non_blank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


#: 标记作为宾语名词（通知/记录/说明等）的定语时，前面的否定框架仍管辖该标记。
_OBJECT_COMPLEMENT_RE = re.compile(
    r"^(?:的|通知|记录|说明|信息|消息|回复|结果|证明|答复|告知|凭证)"
)


def _is_negated_before(
    text: str,
    start: int,
    *,
    marker_end: int | None = None,
    allow_clause_complement: bool = False,
) -> bool:
    """判断标记前的同分句否定是否真正管辖该标记（不依赖固定字数窗口）。

    - 直接否定：否定词（可夹「最终／正式／全部／书面／被／能／予／获得」
      等副词与补足语）紧邻标记，如「订单尚未全部审核通过」「订单未被审核通过」。
    - 否定框架：否定词 + 收到／查询到／显示／核实／确认／认为／说／写明／
      提示等管辖动词，其后直接接标记，或标记作「通知／记录／说明」等宾语
      名词的定语时仍判否定，如「未收到平台已退款的通知」。
    - 内容标记（已退款／已批准／已到账等）在否定框架后还认「框架宾语从句」：
      框架与标记之间无「的」定语、且不是时间/条件从句尾（时/前/后/就）时
      仍判否定，如「未查询到该订单已退款」「没有收到平台通知说已退款」。
    - 定语或条件式否定（商品未过期、商品与描述不符、不影响二次销售、
      未收到货的已退款订单、未发货订单已批准退款等）不满足上述管辖结构，
      不算否定标记。
    """
    local_prefix = _compact(_NEGATION_BREAK_RE.split(text[:start])[-1])
    if not local_prefix:
        return False
    if _DIRECT_NEGATION_TAIL_RE.search(local_prefix):
        return True
    after = text[marker_end:] if marker_end is not None else ""
    has_object_complement = bool(_OBJECT_COMPLEMENT_RE.match(after))
    for frame in _NEGATION_FRAME_RE.finditer(local_prefix):
        rest = local_prefix[frame.end() :]
        if _FRAME_TAIL_RE.fullmatch(rest):
            return True
        if has_object_complement:
            return True
        if allow_clause_complement:
            if "的" in rest:
                # 定语结构后的标记仅在后接中心词缺失（句末）时判否定；
                # 「未收到货的已退款订单」中标记修饰「订单」，不算否定。
                if not after and rest.endswith("的"):
                    return True
                continue
            if _CLAUSE_CONNECTOR_TAIL_RE.search(rest):
                continue
            return True
        if "的" in rest:
            tail = rest.rsplit("的", 1)[-1]
            if _FRAME_TAIL_RE.fullmatch(tail):
                return True
    return False


def _has_positive_marker(
    text: str,
    markers: tuple[str, ...],
    *,
    allow_clause_complement: bool = False,
) -> bool:
    for marker in markers:
        search_from = 0
        while True:
            index = text.find(marker, search_from)
            if index < 0:
                break
            if not _is_negated_before(
                text,
                index,
                marker_end=index + len(marker),
                allow_clause_complement=allow_clause_complement,
            ):
                return True
            search_from = index + 1
    return False


def _has_non_negated_match(
    pattern: re.Pattern[str], text: str
) -> bool:
    return any(
        not _is_negated_before(
            text, match.start(), marker_end=match.end()
        )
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

#: 已退款 / 已完成退款表述（可支持「已经退款」）。
#: 不包含泛化的「已到账／已经到账」，避免到账类原文被当作退款完成；
#: 只有明确写「退款已到账」才同时支持「已经退款」。
_REFUNDED_EVIDENCE_MARKERS = (
    "已经退款",
    "已退款",
    "退款已完成",
    "退款已经完成",
    "退款已到账",
    "已退回",
    "已经退回",
    "退款成功",
)

#: 已到账表述（只支持「已经到账／已到账」，不含仅退款未到账的原文）。
_ARRIVED_EVIDENCE_MARKERS = (
    "退款已到账",
    "已经到账",
    "已到账",
)

#: 「未到账」类否定到账表述（支持「已退款未到账」等结论的缺项核对）。
_NON_ARRIVAL_RE = re.compile(r"(?:尚未|还未|还没有|没有|未|不)到账")

#: 具体金额（如「退您 50 美元」「退您 50 块」「50 欧元」）。
_AMOUNT_RE = re.compile(
    r"(?:退|退还|退回|退款|赔付|赔偿|补偿|补发)"
    r"[^，。；;！!？?\n]{0,12}?(?:您|你|给)?\s*"
    rf"({AMOUNT_NUMBER_PATTERN})\s*({CURRENCY_PATTERN})"
)


def _eligibility_windows(text: str) -> tuple[str, ...]:
    windows: list[str] = []
    for trigger in _ELIGIBILITY_TRIGGER_RE.finditer(text):
        if _is_negated_before(
            text, trigger.start(), marker_end=trigger.end()
        ):
            continue
        tail = text[trigger.end() :]
        context = _ELIGIBILITY_CONTEXT_RE.match(tail)
        window = context.group(0) if context is not None else ""
        if any(verb in window for verb in _ELIGIBILITY_VERBS):
            windows.append(window)
    return tuple(windows)


def _supports_eligibility(text: str) -> bool:
    return bool(_eligibility_windows(text))


def _eligibility_objects(
    text: str, *, all_compound_objects: bool = False
) -> tuple[str, ...]:
    """返回文本中可申请的对象（退货 / 退款 / 换货）。

    原文中的「退换货／退换」同时覆盖退货、退款、换货三个对象；结论侧
    「可申请退换货」沿用既有口径，只需原文支持退货与退款即可成立。
    单独的「换货」只覆盖换货，避免「允许申请退款」被泛化成支持
    「可申请换货」。
    """
    objects: list[str] = []
    for window in _eligibility_windows(text):
        if "退换货" in window or "退换" in window:
            items = (
                ("退货", "退款", "换货")
                if all_compound_objects
                else ("退货", "退款")
            )
            for item in items:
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
    return _has_positive_marker(
        text, _APPROVAL_EVIDENCE_MARKERS, allow_clause_complement=True
    )


def _supports_unconditional(text: str) -> bool:
    return _has_non_negated_match(_UNCONDITIONAL_RE, text)


def _supports_already_refunded(text: str) -> bool:
    return _has_positive_marker(
        text, _REFUNDED_EVIDENCE_MARKERS, allow_clause_complement=True
    )


def _supports_arrived(text: str) -> bool:
    return _has_positive_marker(
        text, _ARRIVED_EVIDENCE_MARKERS, allow_clause_complement=True
    )


def _supports_non_arrival(text: str) -> bool:
    return bool(_NON_ARRIVAL_RE.search(text))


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
        if _is_negated_before(
            evidence,
            match.start(),
            marker_end=match.end(),
            allow_clause_complement=True,
        ):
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
            evidence_objects = _eligibility_objects(
                evidence, all_compound_objects=True
            )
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

    claim_refunded = _has_positive_marker(claim, _REFUNDED_EVIDENCE_MARKERS)
    claim_arrived = _has_positive_marker(claim, _ARRIVED_EVIDENCE_MARKERS)
    if claim_refunded or claim_arrived:
        if claim_arrived:
            aspects.append((("已到账",), _supports_arrived(evidence)))
        if claim_refunded and not claim_arrived:
            aspects.append(
                (("已退款",), _supports_already_refunded(evidence))
            )
        if _NON_ARRIVAL_RE.search(claim):
            aspects.append((("未到账",), _supports_non_arrival(evidence)))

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
