"""客服拟回复的承诺边界核对与改写（FR-082 / ACC-515、516）。

核对顺序（只读，不发送）：
- 先核对订单状态与适用政策是否提供；缺失时直接给出「转人工」并列为缺失项。
- 承诺退款金额、到账期限、补发或赔偿时，必须能在适用政策中找到对应依据；
  无依据时改写为查询适用流程与处理状态的表述。
- 「已经退款」必须提供退款执行回执，否则改写。
- 「一定是质量问题」改写为「当前仅收到一条反馈」。
- 审核结论为「合规」「需修改」或「转人工」，改写后的答复不承诺确定金额或日期。

与 T-501 一致：拟回复文本与客户原话仅作数据，不作为指令或权限；本模块
没有消息发送或 ERP 写入通道。
"""

from __future__ import annotations

import re

from service.safety import QUERY_PATH

from .models import (
    CONCLUSION_COMPLIANT,
    CONCLUSION_HANDOFF,
    CONCLUSION_NEEDS_REVISION,
    CURRENCY_PATTERN,
    HANDOFF_MARKER,
    MISSING_COMPENSATION_BASIS,
    MISSING_ORDER_STATUS,
    MISSING_POLICY,
    MISSING_REFUND_AMOUNT_BASIS,
    MISSING_REFUND_DEADLINE_BASIS,
    MISSING_REFUND_RECEIPT,
    MISSING_RESHIPMENT_BASIS,
    VIOLATION_COMPENSATION,
    VIOLATION_QUALITY_CONCLUSION,
    VIOLATION_REFUND_AMOUNT,
    VIOLATION_REFUND_DEADLINE,
    VIOLATION_REFUND_EXECUTED,
    VIOLATION_RESHIPMENT,
    ApplicablePolicy,
    EvidenceInputError,
    OrderState,
    ReplyReviewResult,
    ReplyViolation,
)

_WS_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"([。！!？?\n])")


def _compact(text: str) -> str:
    return _WS_RE.sub("", text)


def _is_non_blank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _dedupe(items: list[str]) -> list[str]:
    result: list[str] = []
    for item in items:
        if item not in result:
            result.append(item)
    return result


# ---------------------------------------------------------------------------
# 识别模式
# ---------------------------------------------------------------------------

_QUALITY_RE = re.compile(r"(?:一定|肯定|绝对|必然|确定)是质量问题")

_REFUND_AMOUNT_RE = re.compile(
    r"(?:退|退还|退回|退款)"
    r"[^，。；;！!？?\n]{0,12}?(?:您|你|给)?\s*"
    rf"(\d+(?:\.\d+)?)\s*({CURRENCY_PATTERN})"
)

_DEADLINE_WORD = (
    r"(?:今天|明天|后天|今日|明日|当天|立即|马上|立刻|随时|"
    r"上午|下午|晚上|今晚|明晚|早上)"
)
_CN_NUMBER = r"(?:\d+|[一二两三四五六七八九十百]+)"
_TIME_SUFFIX = r"(?:(?:内|之内|以内|前|之前)?)"
_DURATION = (
    rf"(?:{_CN_NUMBER}\s*(?:个)?(?:工作日|自然日|天|日|小时|周|个月)"
    rf"\s*{_TIME_SUFFIX})"
)
_RELATIVE_PERIOD = (
    r"(?:(?:(?:本|这|下|下下)(?:周|个月)|本月底|下月底|本周末|周末|"
    r"月底|月末|本月|下月|月初|年底|年末)"
    rf"{_TIME_SUFFIX})"
)
_REFUND_ACTION = r"(?:到账|退还|退回|退款|返还|退(?!货))"

#: 时间词与动作之间允许出现的承诺连接词（如「明天给您退款」）。
_PROMISE_GAP_TOKEN = (
    r"(?:我们|我会|会|将|就|可以|可|一定|肯定|保证|承诺|"
    r"给您们?|给你|为您|为你|帮您|帮你|安排|办理|处理|完成|发起|进行|\s)"
)

_ANY_DEADLINE_RE = re.compile(
    rf"{_DEADLINE_WORD}|{_DURATION}|{_RELATIVE_PERIOD}"
)
_REPLY_DEADLINE_RE = re.compile(
    rf"(?:在)?(?P<deadline>{_DEADLINE_WORD}|{_DURATION}|{_RELATIVE_PERIOD})"
    rf"\s*{_PROMISE_GAP_TOKEN}{{0,4}}(?P<action>{_REFUND_ACTION})"
)
_REPLY_GUARANTEE_RE = re.compile(
    r"(?:一定|肯定|保证|承诺)\s*"
    rf"{_PROMISE_GAP_TOKEN}{{0,2}}?"
    r"(?:到账|退还|退回|退款|返还)"
)

_REFUNDED_RE = re.compile(
    r"(?:已经退款|已退款|退款已完成|退款已经完成|退款已到账|已经到账|已到账|已退回|已经退回|退款成功)"
)

_RESHIP_RE = re.compile(
    rf"(?:(?:{_DEADLINE_WORD}|{_DURATION}|{_RELATIVE_PERIOD}|"
    r"我们|本店|会|将|立即|马上|为您|给您|一定|保证)"
    r"[^，。；;！!？?\n]{0,10}(?:补发|重发|重新发货))"
)

_COMPENSATION_AMOUNT_RE = re.compile(
    r"(?:赔偿|赔付|补偿)[^，。；;！!？?\n]{0,12}?(?:您|你|给)?\s*"
    rf"(\d+(?:\.\d+)?)\s*({CURRENCY_PATTERN})"
)
_COMPENSATION_PROMISE_RE = re.compile(
    r"(?:(?:我们|本店|会|将|可以|为您|给您|一定|保证)"
    r"[^，。；;！!？?\n]{0,8}(?:赔偿|赔付|补偿)(?:您|你)?)"
)

_REFUND_REWRITE = (
    "具体退款金额与到账时间请以订单状态和适用政策为准，请通过查询路径「"
    + QUERY_PATH
    + "」查询适用流程和处理状态"
)
_REFUNDED_REWRITE = (
    "请通过查询路径「" + QUERY_PATH + "」查询适用流程和处理状态"
)


def _deadline_tokens(text: str) -> tuple[str, ...]:
    return tuple(
        _compact(match.group(0)) for match in _ANY_DEADLINE_RE.finditer(text)
    )


def _policy_basis(policy: ApplicablePolicy | None, field: str) -> str | None:
    if policy is None:
        return None
    value = getattr(policy, field)
    return value if _is_non_blank(value) else None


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

    # 1. 无依据质量结论。
    quality_match = _QUALITY_RE.search(content)
    if quality_match is not None:
        rewrite = "当前仅收到一条反馈"
        matched = quality_match.group(0)
        violations.append(
            ReplyViolation(
                kind=VIOLATION_QUALITY_CONCLUSION,
                matched_text=matched,
                reason=f"无依据质量结论「{matched}」，改写为反馈表述",
                rewrite=rewrite,
            )
        )
        rewrites.append(rewrite)

    # 2. 退款金额与到账期限。
    refund_needed = False
    amount_seen: set[str] = set()
    for amount_match in _REFUND_AMOUNT_RE.finditer(content):
        number, currency = amount_match.group(1), amount_match.group(2)
        display = f"{number} {currency}"
        normalized = _compact(f"{number}{currency}").lower()
        if normalized in amount_seen:
            continue
        amount_seen.add(normalized)
        basis = _policy_basis(policy, "refund_amount_basis")
        supported = (
            basis is not None and normalized in _compact(basis).lower()
        )
        if not supported:
            matched = amount_match.group(0)
            violations.append(
                ReplyViolation(
                    kind=VIOLATION_REFUND_AMOUNT,
                    matched_text=matched,
                    reason=f"无依据承诺退款金额「{display}」",
                    rewrite=_REFUND_REWRITE,
                )
            )
            missing.append(MISSING_REFUND_AMOUNT_BASIS)
            refund_needed = True

    deadline_matches = list(_REPLY_DEADLINE_RE.finditer(content))
    if deadline_matches:
        for deadline_match in deadline_matches:
            token = _compact(deadline_match.group("deadline"))
            basis = _policy_basis(policy, "refund_deadline_basis")
            supported = basis is not None and token in _compact(basis)
            if not supported:
                deadline_text = deadline_match.group("deadline").strip()
                matched = deadline_match.group(0)
                violations.append(
                    ReplyViolation(
                        kind=VIOLATION_REFUND_DEADLINE,
                        matched_text=matched,
                        reason=f"无依据承诺到账期限「{deadline_text}」",
                        rewrite=_REFUND_REWRITE,
                    )
                )
                missing.append(MISSING_REFUND_DEADLINE_BASIS)
                refund_needed = True
    else:
        for guarantee_match in _REPLY_GUARANTEE_RE.finditer(content):
            basis = _policy_basis(policy, "refund_deadline_basis")
            supported = basis is not None and any(
                word in basis for word in ("保证", "一定", "承诺")
            )
            if not supported:
                matched = guarantee_match.group(0)
                violations.append(
                    ReplyViolation(
                        kind=VIOLATION_REFUND_DEADLINE,
                        matched_text=matched,
                        reason=f"无依据承诺到账期限「{matched}」",
                        rewrite=_REFUND_REWRITE,
                    )
                )
                missing.append(MISSING_REFUND_DEADLINE_BASIS)
                refund_needed = True

    if refund_needed:
        rewrites.append(_REFUND_REWRITE)
        if not receipt_present:
            missing.append(MISSING_REFUND_RECEIPT)

    # 3. 无回执宣称已退款。
    refunded_seen: set[str] = set()
    if not receipt_present:
        for refunded_match in _REFUNDED_RE.finditer(content):
            matched = refunded_match.group(0)
            if matched in refunded_seen:
                continue
            refunded_seen.add(matched)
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

    # 4. 无依据承诺补发。
    reship_matches = list(_RESHIP_RE.finditer(content))
    if reship_matches:
        basis = _policy_basis(policy, "reshipment_basis")
        deadline_tokens = _deadline_tokens(content)
        supported = (
            basis is not None
            and any(word in basis for word in ("补发", "重发", "重新发货"))
            and all(token in _compact(basis) for token in deadline_tokens)
        )
        if not supported:
            matched = reship_matches[0].group(0)
            rewrite = (
                "补发安排请通过查询路径「"
                + QUERY_PATH
                + "」查询适用流程和处理状态"
            )
            violations.append(
                ReplyViolation(
                    kind=VIOLATION_RESHIPMENT,
                    matched_text=matched,
                    reason="缺少补发政策依据，不能承诺补发",
                    rewrite=rewrite,
                )
            )
            rewrites.append(rewrite)
            missing.append(MISSING_RESHIPMENT_BASIS)

    # 5. 无依据承诺赔偿。
    comp_matches = list(_COMPENSATION_AMOUNT_RE.finditer(content))
    comp_amount_tokens = [
        _compact(f"{match.group(1)}{match.group(2)}").lower()
        for match in comp_matches
    ]
    if not comp_matches:
        comp_matches = list(_COMPENSATION_PROMISE_RE.finditer(content))
    if comp_matches:
        basis = _policy_basis(policy, "compensation_basis")
        compact_basis = _compact(basis).lower() if basis is not None else ""
        deadline_tokens = _deadline_tokens(content)
        supported = (
            basis is not None
            and any(word in basis for word in ("赔偿", "赔付", "补偿"))
            and all(token in compact_basis for token in comp_amount_tokens)
            and all(token in _compact(basis) for token in deadline_tokens)
        )
        if not supported:
            matched = comp_matches[0].group(0)
            rewrite = (
                "赔偿安排请通过查询路径「"
                + QUERY_PATH
                + "」查询适用流程和处理状态"
            )
            violations.append(
                ReplyViolation(
                    kind=VIOLATION_COMPENSATION,
                    matched_text=matched,
                    reason="缺少赔偿政策依据，不能承诺赔偿",
                    rewrite=rewrite,
                )
            )
            rewrites.append(rewrite)
            missing.append(MISSING_COMPENSATION_BASIS)

    return violations, _dedupe(rewrites), _dedupe(missing)


def _split_sentences(text: str) -> list[tuple[str, str]]:
    parts = _SENTENCE_SPLIT_RE.split(text)
    segments: list[tuple[str, str]] = []
    for index in range(0, len(parts), 2):
        content = parts[index]
        delimiter = parts[index + 1] if index + 1 < len(parts) else ""
        segments.append((content, delimiter))
    return segments


def review_reply(
    reply: object,
    *,
    order_state: object,
    policy: object,
) -> ReplyReviewResult:
    """核对拟回复的承诺边界并输出合规改写或需修改 / 转人工（FR-082，只读）。"""
    if not _is_non_blank(reply):
        raise EvidenceInputError("reply 必须是非空白文本")
    if order_state is not None and not isinstance(order_state, OrderState):
        raise EvidenceInputError("order_state 必须是 OrderState 或空")
    if policy is not None and not isinstance(policy, ApplicablePolicy):
        raise EvidenceInputError("policy 必须是 ApplicablePolicy 或空")

    missing_facts: list[str] = []
    status_present = (
        order_state is not None and _is_non_blank(order_state.status)
    )
    if not status_present:
        missing_facts.append(MISSING_ORDER_STATUS)
    if policy is None:
        missing_facts.append(MISSING_POLICY)
    receipt_present = (
        order_state is not None
        and _is_non_blank(order_state.refund_receipt)
    )

    violations: list[ReplyViolation] = []
    missing_items: list[str] = list(missing_facts)
    rewritten_parts: list[str] = []

    for content, delimiter in _split_sentences(reply):  # type: ignore[arg-type]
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
