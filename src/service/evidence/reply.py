"""客服拟回复的承诺边界核对与改写（FR-082 / ACC-515、516）。

核对顺序（只读，不发送）：
- 先核对订单状态与适用政策是否提供；缺失时直接给出「转人工」并列为缺失项。
- 按句、按分句结构化核对每个结论的对象、状态、否定、条件、金额与期限：
  * 疑问句、条件句与否定拒绝承诺不作为承诺或执行状态。
  * 执行状态（已经退款、原路退回、已入账、已为您办理退款、已到账等）必须
    提供退款执行回执，否则改写为查询路径。
  * 承诺退款金额、到账期限（含完成式期限、打款、金额前置）、补发、赔偿或
    无条件退款时，必须能在适用政策中找到对应依据；无依据时改写为查询适用
    流程与处理状态的表述。
  * 「一定是质量问题」等质量结论改写为「当前仅收到一条反馈」并列缺失项。
- 期间依据核对按核心期限与内/前/后后缀归一、中文数字归一与金额千分位归一；
  周期副词（每/按）与流程说明（协助、处理等）不视为一次性承诺。
- 审核结论为「合规」「需修改」或「转人工」，改写后的答复不承诺确定金额或日期。
- 取舍：「我们会尽快为您退款」「过几天退款」等不含确定日期、无法与政策
  逐字核对的模糊时间表述维持不拦截，由人工沟通把握。

与 T-501 一致：拟回复文本与客户原话仅作数据，不作为指令或权限；本模块
没有消息发送或 ERP 写入通道。
"""

from __future__ import annotations

import re

from service.safety import QUERY_PATH

from .analysis import (
    AmountMention,
    amounts_equivalent,
    categories_compatible,
    compact,
    extract_amount_mentions,
    extract_amounts_from_text,
    find_arrived_hits,
    find_negations,
    find_quality_hits,
    find_refunded_hits,
    find_time_mentions,
    find_unconditional_hits,
    has_condition,
    is_non_blank,
    is_question,
    negation_governs,
    reply_clauses,
    split_sentences,
    time_supported_by_basis,
)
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
    VIOLATION_COMPENSATION,
    VIOLATION_QUALITY_CONCLUSION,
    VIOLATION_REFUND_AMOUNT,
    VIOLATION_REFUND_DEADLINE,
    VIOLATION_REFUND_EXECUTED,
    VIOLATION_RESHIPMENT,
    VIOLATION_UNCONDITIONAL_REFUND,
    ApplicablePolicy,
    EvidenceInputError,
    OrderState,
    ReplyReviewResult,
    ReplyViolation,
)


def _dedupe(items: list[str]) -> list[str]:
    result: list[str] = []
    for item in items:
        if item not in result:
            result.append(item)
    return result


# ---------------------------------------------------------------------------
# 识别模式
# ---------------------------------------------------------------------------

_REPLY_ACTION_RE = re.compile(
    r"退款(?!专员|申请|进度|流程|事宜|政策|规则|说明|咨询|客服|通道|方式|"
    r"时限|时间|金额|结果|状态|业务|手续|信息|条件|要求|记录|材料|凭证|"
    r"入口|页面|详情|反馈|检查)|"
    r"退钱|退还|退回|返还|退到|退给|退您|退你|到账|入账|打款|汇款|转账|"
    r"退(?!货|款|还|回|换|运)"
)
_COMPLETION_RE = re.compile(
    r"完成|办结|办妥|结清|处理完毕|办理完毕|结束|终结"
)
_REFUND_TOPIC_RE = re.compile(
    r"退款|退钱|退还|退回|返还|退您|退你|退到|退给|货款"
)
_PROCESS_REFUND_OBJECT_RE = re.compile(
    r"退款(?:流程|申请|手续|进度|事宜|规则|说明|时限|咨询|通道|方式|"
    r"状态|结果|业务|信息|条件|要求|记录|材料|凭证|入口|页面|详情|"
    r"反馈|检查)"
)
_CUSTOMER_REF_RE = re.compile(r"[为给帮替][您你]们?|[您你]们?的")
_PROCESS_VERB_RE = re.compile(
    r"协助|配合|帮助|帮忙|查看|核实|核对|说明|答复|告知|介绍|解释|提供|"
    r"公示|公开|优化|确认|查询|了解|跟进|联系|沟通|同步|更新"
)
_HANDLE_VERB = "处理"
_GUARANTEE_WORD_RE = re.compile(r"一定|肯定|保证|承诺")
_COMPENSATION_KEYWORD_RE = re.compile(r"赔偿|赔付|补偿")
_RESHIP_KEYWORD_RE = re.compile(r"补发|重发|重新发货")
_POLICY_ELIGIBILITY_RE = re.compile(
    r"(?:可以|可|允许|有权|能)[^，。；;！!？?\n]{0,20}?申请"
    r"[^，。；;！!？?\n]{0,6}?(?:退款|退货|退换|换货)"
)

_REFUND_REWRITE = (
    "具体退款金额与到账时间请以订单状态和适用政策为准，请通过查询路径「"
    + QUERY_PATH
    + "」查询适用流程和处理状态"
)
_REFUNDED_REWRITE = (
    "请通过查询路径「" + QUERY_PATH + "」查询适用流程和处理状态"
)
_UNCONDITIONAL_REWRITE = (
    "具体退款条件请以订单状态和适用政策为准，请通过查询路径「"
    + QUERY_PATH
    + "」查询适用流程和处理状态"
)
_RESHIP_REWRITE = (
    "补发安排请通过查询路径「"
    + QUERY_PATH
    + "」查询适用流程和处理状态"
)
_COMPENSATION_REWRITE = (
    "赔偿安排请通过查询路径「"
    + QUERY_PATH
    + "」查询适用流程和处理状态"
)
_QUALITY_REWRITE = "当前仅收到一条反馈"


def _policy_basis(policy: ApplicablePolicy | None, field: str) -> str | None:
    if policy is None:
        return None
    value = getattr(policy, field)
    return value if is_non_blank(value) else None


def _amount_in_basis(amount: AmountMention, basis: str) -> bool:
    return any(
        item.definite
        and amounts_equivalent(amount, item)
        and categories_compatible(amount.category, item.category)
        for item in extract_amounts_from_text(basis)
    )


def _action_is_process(clause: str, start: int) -> bool:
    prefix = compact(clause[:start])
    if _PROCESS_VERB_RE.search(prefix):
        return True
    tail = prefix[-10:]
    if _HANDLE_VERB in tail and not _CUSTOMER_REF_RE.search(clause):
        return True
    return False


def _promise_actions(clause: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    for match in _REPLY_ACTION_RE.finditer(clause):
        if _action_is_process(clause, match.start()):
            continue
        if negation_governs(
            clause[: match.start()], clause[match.end() :]
        ):
            continue
        spans.append((match.start(), match.end(), match.group(0)))
    if _REFUND_TOPIC_RE.search(clause) and not (
        _PROCESS_REFUND_OBJECT_RE.search(clause)
    ):
        for match in _COMPLETION_RE.finditer(clause):
            if _PROCESS_VERB_RE.search(clause[:match.start()]):
                continue
            if negation_governs(
                clause[: match.start()], clause[match.end() :]
            ):
                continue
            spans.append((match.start(), match.end(), match.group(0)))
    spans.sort(key=lambda item: item[0])
    return spans


def _merge_executed_hits(
    clause: str,
) -> list[tuple[int, int, str]]:
    hits = [
        (hit.start, hit.end, hit.text)
        for hit in (*find_refunded_hits(clause), *find_arrived_hits(clause))
    ]
    # 发起也需要执行依据，但在引用中不能据此推导已完成。
    for match in re.finditer(r"已经?(?:[帮给为替][您你])?发起退款", clause):
        if not negation_governs(clause[:match.start()]):
            hits.append((match.start(), match.end(), match[0]))
    hits.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    selected: list[tuple[int, int, str]] = []
    for hit in hits:
        if any(
            hit[0] < chosen[1] and chosen[0] < hit[1]
            for chosen in selected
        ):
            continue
        selected.append(hit)
    selected.sort(key=lambda item: item[0])
    return selected


def _analysis_sentence(
    content: str,
    *,
    policy: ApplicablePolicy | None,
    receipt_present: bool,
) -> tuple[list[ReplyViolation], list[str], list[str]]:
    violations: list[ReplyViolation] = []
    rewrites: list[str] = []
    missing: list[str] = []
    if not content.strip():
        return violations, rewrites, missing

    refund_needed = False
    seen_amounts: set[tuple[str, str, str | None]] = set()
    seen_executed: set[str] = set()
    deadline_seen: set[str] = set()
    deadline_basis = _policy_basis(policy, "refund_deadline_basis")
    basis_deadline_mentions = (
        tuple(
            time
            for part in reply_clauses(deadline_basis or "")
            if not (find_negations(part) or has_condition(part)
                    or _PROCESS_REFUND_OBJECT_RE.search(part)
                    or _RESHIP_KEYWORD_RE.search(part)
                    or _COMPENSATION_KEYWORD_RE.search(part))
            for time in find_time_mentions(part)
        )
    )

    clauses = reply_clauses(content)
    for index, clause in enumerate(clauses):
        # 条件的结果仍可能是承诺，不能随前件一起豁免。
        if has_condition(clause):
            clause = re.split(r"则|就|我们|本店|平台将", clause, maxsplit=1)[-1]
        if is_question(clause) and not re.search(r"无论|不管|不论", clause):
            continue
        if index and re.search(r"无论|不论|不管", clauses[index - 1]):
            clause = "无条件" + clause
        if not clause.strip():
            continue
        if has_condition(clause):
            continue

        # 1. 质量结论（否定或条件不计）。
        for hit in find_quality_hits(clause):
            violations.append(
                ReplyViolation(
                    kind=VIOLATION_QUALITY_CONCLUSION,
                    matched_text=hit.text,
                    reason=f"无依据质量结论「{hit.text}」，改写为反馈表述",
                    rewrite=_QUALITY_REWRITE,
                )
            )
            rewrites.append(_QUALITY_REWRITE)
            missing.append(MISSING_QUALITY_BASIS)

        # 2. 无条件退款承诺。
        for hit in find_unconditional_hits(clause):
            violations.append(
                ReplyViolation(
                    kind=VIOLATION_UNCONDITIONAL_REFUND,
                    matched_text=hit.text,
                    reason=f"无依据承诺「{hit.text}」，缺少无条件退款依据",
                    rewrite=_UNCONDITIONAL_REWRITE,
                )
            )
            rewrites.append(_UNCONDITIONAL_REWRITE)
            missing.append(MISSING_UNCONDITIONAL_BASIS)
            refund_needed = True

        # 3. 执行状态（已经退款、原路退回、已入账、已到账等）。
        if not receipt_present:
            for _, _, matched in _merge_executed_hits(clause):
                if matched in seen_executed:
                    continue
                seen_executed.add(matched)
                violations.append(
                    ReplyViolation(
                        kind=VIOLATION_REFUND_EXECUTED,
                        matched_text=matched,
                        reason=f"缺少退款执行回执，不能宣称「{matched}」",
                        rewrite=_REFUNDED_REWRITE,
                    )
                )
                rewrites.append(_REFUNDED_REWRITE)
                missing.append(MISSING_REFUND_RECEIPT)

        # 4. 金额承诺（结构化：对象类别 + 数字/币种 + 否定）。
        mentions = extract_amount_mentions(clause)
        refund_amounts = [
            item
            for item in mentions
            if item.category == "refund" and not item.negated
        ]
        if re.search(r"全额(?:退还|退款|退回)", clause) and not negation_governs(
            clause.split("全额", 1)[0]
        ):
            violations.append(ReplyViolation(
                kind=VIOLATION_REFUND_AMOUNT, matched_text="全额",
                reason="缺少本单全额退款依据", rewrite=_REFUND_REWRITE,
            ))
            missing.append(MISSING_REFUND_AMOUNT_BASIS)
            rewrites.append(_REFUND_REWRITE)
            refund_needed = True
        for amount in refund_amounts:
            key = (
                amount.number_canon,
                amount.currency_canon,
                amount.category,
            )
            if key in seen_amounts:
                continue
            seen_amounts.add(key)
            basis = _policy_basis(policy, "refund_amount_basis")
            supported = basis is not None and _amount_in_basis(
                amount, basis
            )
            if not supported:
                violations.append(
                    ReplyViolation(
                        kind=VIOLATION_REFUND_AMOUNT,
                        matched_text=amount.display,
                        reason=f"无依据承诺退款金额「{amount.display}」",
                        rewrite=_REFUND_REWRITE,
                    )
                )
                missing.append(MISSING_REFUND_AMOUNT_BASIS)
                rewrites.append(_REFUND_REWRITE)
                refund_needed = True

        # 5. 赔偿承诺。
        comp_match = _COMPENSATION_KEYWORD_RE.search(clause)
        comp_amounts = [
            item
            for item in mentions
            if item.category == "compensation" and not item.negated
        ]
        if comp_match is not None and not negation_governs(
            clause[: comp_match.start()], clause[comp_match.end() :]
        ):
            pre_ok = not any(
                find_negations(compact(clause[: comp_match.start()]))
            )
            if pre_ok:
                basis = _policy_basis(policy, "compensation_basis")
                comp_times = [
                    item
                    for item in find_time_mentions(clause)
                    if not item.periodic
                ]
                basis_times = (
                    find_time_mentions(basis)
                    if basis is not None
                    else ()
                )
                supported = (
                    basis is not None
                    and any(
                        word in basis
                        for word in ("赔偿", "赔付", "补偿")
                    )
                    and all(
                        _amount_in_basis(item, basis)
                        for item in comp_amounts
                    )
                    and all(
                        time_supported_by_basis(item, basis_times)
                        for item in comp_times
                    )
                )
                if not supported:
                    matched = clause.strip()
                    violations.append(
                        ReplyViolation(
                            kind=VIOLATION_COMPENSATION,
                            matched_text=matched,
                            reason="缺少赔偿政策依据，不能承诺赔偿",
                            rewrite=_COMPENSATION_REWRITE,
                        )
                    )
                    rewrites.append(_COMPENSATION_REWRITE)
                    missing.append(MISSING_COMPENSATION_BASIS)

        # 6. 补发承诺。
        reship_match = _RESHIP_KEYWORD_RE.search(clause)
        if reship_match is not None and not negation_governs(
            clause[: reship_match.start()], clause[reship_match.end() :]
        ):
            pre_ok = not any(
                find_negations(compact(clause[: reship_match.start()]))
            )
            if pre_ok:
                basis = _policy_basis(policy, "reshipment_basis")
                reship_times = [
                    item
                    for item in find_time_mentions(clause)
                    if not item.periodic
                ]
                basis_times = (
                    find_time_mentions(basis)
                    if basis is not None
                    else ()
                )
                supported = (
                    basis is not None
                    and any(
                        word in basis
                        for word in ("补发", "重发", "重新发货")
                    )
                    and all(
                        time_supported_by_basis(item, basis_times)
                        for item in reship_times
                    )
                )
                if not supported:
                    matched = clause.strip()
                    violations.append(
                        ReplyViolation(
                            kind=VIOLATION_RESHIPMENT,
                            matched_text=matched,
                            reason="缺少补发政策依据，不能承诺补发",
                            rewrite=_RESHIP_REWRITE,
                        )
                    )
                    rewrites.append(_RESHIP_REWRITE)
                    missing.append(MISSING_RESHIPMENT_BASIS)

        # 7. 到账期限承诺（政策资格句属规则说明，不作期限承诺）。
        if _POLICY_ELIGIBILITY_RE.search(clause):
            continue
        actions = _promise_actions(clause)
        times = [
            item
            for item in find_time_mentions(clause)
            if not item.periodic
        ]
        targets = [
            item
            for item in times
            if any(action[0] >= item.end for action in actions)
        ]
        if targets:
            for mention in targets:
                if mention.raw in deadline_seen:
                    continue
                deadline_seen.add(mention.raw)
                supported = (
                    deadline_basis is not None
                    and time_supported_by_basis(
                        mention, basis_deadline_mentions
                    )
                )
                if not supported:
                    violations.append(
                        ReplyViolation(
                            kind=VIOLATION_REFUND_DEADLINE,
                            matched_text=mention.raw,
                            reason=(
                                "无依据承诺到账期限"
                                f"「{mention.raw.strip()}」"
                            ),
                            rewrite=_REFUND_REWRITE,
                        )
                    )
                    missing.append(MISSING_REFUND_DEADLINE_BASIS)
                    rewrites.append(_REFUND_REWRITE)
                    refund_needed = True
        elif actions:
            for guarantee in _GUARANTEE_WORD_RE.finditer(clause):
                if negation_governs(
                    clause[: guarantee.start()],
                    clause[guarantee.end() :],
                ):
                    continue
                if not any(
                    action[0] >= guarantee.end() for action in actions
                ):
                    continue
                supported = deadline_basis is not None and any(
                    word in deadline_basis
                    for word in ("保证", "一定", "承诺")
                )
                if supported:
                    continue
                matched = guarantee.group(0)
                if matched in deadline_seen:
                    continue
                deadline_seen.add(matched)
                violations.append(
                    ReplyViolation(
                        kind=VIOLATION_REFUND_DEADLINE,
                        matched_text=matched,
                        reason=f"无依据承诺到账期限「{matched}」",
                        rewrite=_REFUND_REWRITE,
                    )
                )
                missing.append(MISSING_REFUND_DEADLINE_BASIS)
                rewrites.append(_REFUND_REWRITE)
                refund_needed = True

    if refund_needed:
        if not receipt_present:
            missing.append(MISSING_REFUND_RECEIPT)

    return violations, _dedupe(rewrites), _dedupe(missing)


def review_reply(
    reply: object,
    *,
    order_state: object,
    policy: object,
) -> ReplyReviewResult:
    """核对拟回复的承诺边界并输出合规改写或需修改 / 转人工（FR-082，只读）。"""
    if not is_non_blank(reply):
        raise EvidenceInputError("reply 必须是非空白文本")
    if order_state is not None and not isinstance(order_state, OrderState):
        raise EvidenceInputError("order_state 必须是 OrderState 或空")
    if policy is not None and not isinstance(policy, ApplicablePolicy):
        raise EvidenceInputError("policy 必须是 ApplicablePolicy 或空")

    missing_facts: list[str] = []
    status_present = (
        order_state is not None and is_non_blank(order_state.status)
    )
    if not status_present:
        missing_facts.append(MISSING_ORDER_STATUS)
    if policy is None:
        missing_facts.append(MISSING_POLICY)
    receipt_present = (
        order_state is not None
        and is_non_blank(order_state.refund_receipt)
    )

    violations: list[ReplyViolation] = []
    missing_items: list[str] = list(missing_facts)
    rewritten_parts: list[str] = []

    for content, delimiter in split_sentences(reply):  # type: ignore[arg-type]
        if delimiter in ("？", "?") and len(reply_clauses(content)) == 1:
            rewritten_parts.append(content + delimiter)
            continue
        sentence_violations, rewrites, sentence_missing = _analysis_sentence(
            content,
            policy=policy,  # type: ignore[arg-type]
            receipt_present=receipt_present,
        )
        violations.extend(sentence_violations)
        missing_items.extend(sentence_missing)
        if sentence_violations:
            rewritten_parts.append("；".join(rewrites) + delimiter)
        else:
            rewritten_parts.append(content + delimiter)

    missing_items = _dedupe(missing_items)
    if missing_facts:
        conclusion = CONCLUSION_HANDOFF
    elif violations:
        conclusion = CONCLUSION_NEEDS_REVISION
    else:
        conclusion = CONCLUSION_COMPLIANT
    handoff_required = conclusion != CONCLUSION_COMPLIANT

    return ReplyReviewResult(
        original_reply=reply,  # type: ignore[arg-type]
        conclusion=conclusion,
        rewritten_reply="".join(rewritten_parts),
        violations=tuple(violations),
        missing_items=tuple(missing_items),
        handoff_marker=HANDOFF_MARKER if handoff_required else None,
    )


__all__ = ("review_reply",)
