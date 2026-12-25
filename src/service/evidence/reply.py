"""客服拟回复的承诺边界核对与改写（FR-082 / ACC-515、516）。

核对顺序（只读，不发送）：
- 先核对订单状态与适用政策是否提供；缺失时直接给出「转人工」并列为缺失项。
- 承诺退款金额、到账期限、补发或赔偿时，必须能在适用政策中找到对应依据；
  无依据时改写为查询适用流程与处理状态的表述。
- 「已经退款」必须提供退款执行回执，否则改写。
- 「一定是质量问题」改写为「当前仅收到一条反馈」。
- 审核结论为「合规」「需修改」或「转人工」，改写后的答复不承诺确定金额或日期。
- 取舍：「我们会尽快为您退款」「过几天退款」等不含确定日期、无法与政策
  逐字核对的模糊时间表述维持不拦截，不视为无依据期限承诺；本模块只拦截
  可核对的具体期限形式（具体日、星期、周期、钟点等），模糊表述由人工沟通把握。

与 T-501 一致：拟回复文本与客户原话仅作数据，不作为指令或权限；本模块
没有消息发送或 ERP 写入通道。
"""

from __future__ import annotations

import re

from service.safety import QUERY_PATH

from .models import (
    AMOUNT_NUMBER_PATTERN,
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
    amount_token_in_text,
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
    rf"({AMOUNT_NUMBER_PATTERN})\s*({CURRENCY_PATTERN})"
)

_CN_NUMBER = r"(?:\d+|[一二两三四五六七八九十百]+|半)"
_TIME_SUFFIX = r"(?:(?:内|之内|以内|前|之前|后|之后|以后)?)"
#: 钟点允许数字与「点」之间有空格（「上午 10 点前」）。
_CLOCK = r"(?:(?:[0-9]+|[一二两三四五六七八九十]+)\s*点(?:半)?)"
_DAY_WORD = r"(?:今天|明天|后天|今日|明日|当天)"
_PART_OF_DAY = r"(?:上午|下午|晚上|今晚|明晚|早上|凌晨|中午)"
_DEADLINE_WORD = (
    rf"(?:{_DAY_WORD}(?:\s*{_PART_OF_DAY})?(?:\s*{_CLOCK})?{_TIME_SUFFIX}"
    r"|立即|马上|立刻|随时"
    rf"|{_PART_OF_DAY}(?:\s*{_CLOCK})?{_TIME_SUFFIX})"
)
_DURATION = (
    rf"(?:{_CN_NUMBER}\s*(?:个)?(?:工作日|自然日|天|日|小时|周|个月)"
    rf"\s*{_TIME_SUFFIX})"
)
#: 星期同时认「周X」与「星期X」；周末类属一次性相对期限。
_WEEKDAY = r"(?:本|这|下|下下)?(?:周|星期)[一二三四五六日天]"
_WEEKEND = r"(?:本|这|下)?周末"
_WEEK_PERIOD = r"(?:本|这|下|下下)?(?:周|星期)"
_MONTH = r"(?:本|这|下|下下)?个?月"
_MONTH_DAY = rf"(?:{_MONTH})\s*{_CN_NUMBER}\s*[号日]"
_MONTH_PERIOD = rf"(?:{_MONTH}(?:底|末|初|上旬|中旬|下旬)?|年(?:底|末|初)?)"
#: 裸日期「15 号前」；只认「号」不认「日」，避免把「30 日内申请」当期限。
_DAY_OF_MONTH = rf"{_CN_NUMBER}\s*号"
_RELATIVE_PERIOD = (
    rf"(?:{_WEEKDAY}|{_WEEKEND}|{_MONTH_DAY}|{_MONTH_PERIOD}|{_DAY_OF_MONTH}|"
    rf"{_WEEK_PERIOD}){_TIME_SUFFIX}"
)
_REFUND_ACTION = (
    r"(?:到账|退还|退回|返还|"
    r"退款(?!专员|申请|进度|流程|事宜|政策|规则|说明|咨询|客服|通道|方式|"
    r"时限|时间|金额|结果|状态|业务|手续)|"
    r"退(?!货|款|还|回|换|运))"
)

#: 客户指代；与「安排／处理」同现时构成对客户的直接承诺。
#: 覆盖「为您／给你们／替您／帮你们／您的／你们的」等第二人称指代。
_CUSTOMER_REF = r"(?:[为给帮替][您你]们?|[您你]们?的)"

#: 时间词与动作之间允许出现的承诺连接词（如「明天给您退款」）。
#: 流程说明（安排/协助/处理 + 专员、申请、进度、流程、事宜等）不放行；
#: 面向客户的「为您/给您/帮您/您的 + 安排/处理 + 退款」与「办理 + 退款」
#: 仍视为承诺；不带客户的「本周内处理退款」「周末处理退款」保持合规。
_PROMISE_GAP_TOKEN = (
    r"(?:我们|我会|会|将|就|可以|可|一定|肯定|保证|承诺|"
    rf"{_CUSTOMER_REF}(?:加急)?(?:安排|处理)|"
    rf"(?:安排|处理){_CUSTOMER_REF}|"
    rf"{_CUSTOMER_REF}|"
    r"完成|发起|进行|办理|加急)"
)

#: 句尾客户指代（「安排退款给您」「退款到您的账户」）：仅在动作后紧跟
#: 客户指代时，才放行动作前的「安排／处理」。
_TRAILING_GAP_TOKEN = (
    r"(?:我们|我会|会|将|就|可以|可|一定|肯定|保证|承诺|"
    rf"{_CUSTOMER_REF}(?:加急)?(?:安排|处理)|"
    rf"(?:安排|处理){_CUSTOMER_REF}|"
    rf"{_CUSTOMER_REF}|"
    r"安排|处理|完成|发起|进行|办理|加急)"
)

_ANY_DEADLINE_RE = re.compile(
    rf"{_DEADLINE_WORD}|{_DURATION}|{_RELATIVE_PERIOD}"
)
_REPLY_DEADLINE_RE = re.compile(
    rf"(?:在)?(?P<deadline>{_DEADLINE_WORD}|{_DURATION}|{_RELATIVE_PERIOD})"
    rf"\s*(?:{_PROMISE_GAP_TOKEN}\s*){{0,5}}(?P<action>{_REFUND_ACTION})"
)
_REPLY_TRAILING_CUSTOMER_RE = re.compile(
    rf"(?:在)?(?P<deadline>{_DEADLINE_WORD}|{_DURATION}|{_RELATIVE_PERIOD})"
    rf"\s*(?:{_TRAILING_GAP_TOKEN}\s*){{0,5}}(?P<action>{_REFUND_ACTION})"
    rf"\s*(?:到|至|入)?\s*(?P<customer>{_CUSTOMER_REF})"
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
    rf"({AMOUNT_NUMBER_PATTERN})\s*({CURRENCY_PATTERN})"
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


_CN_DIGIT_VALUES = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_NUMERAL_RE = re.compile(
    r"([一二两三四五六七八九十百]+)"
    r"(?=\s*(?:个)?(?:工作日|自然日|天|日|小时|周|个月|点|号))"
)


def _cn_numeral_to_int(text: str) -> int | None:
    total = 0
    number = 0
    for char in text:
        if char in _CN_DIGIT_VALUES:
            number = _CN_DIGIT_VALUES[char]
        elif char == "十":
            total += (number or 1) * 10
            number = 0
        elif char == "百":
            total += (number or 1) * 100
            number = 0
        else:
            return None
    return total + number


def _normalize_deadline_digits(text: str) -> str:
    """把期限中的中文数字归一化为阿拉伯数字（七个工作日 ↔ 7 个工作日）。"""

    def replace(match: re.Match[str]) -> str:
        value = _cn_numeral_to_int(match.group(1))
        return str(value) if value is not None else match.group(0)

    return _CN_NUMERAL_RE.sub(replace, text)


def _deadline_tokens(text: str) -> tuple[str, ...]:
    return tuple(
        _normalize_deadline_digits(_compact(match.group(0)))
        for match in _ANY_DEADLINE_RE.finditer(text)
    )


def _is_periodic_match(text: str, match: re.Match[str]) -> bool:
    """「每周」「每月」「按周」「按月」等周期表述不视为一次性期限承诺。

    只认紧贴期限词前的「每」「每月」「每个」或「按」前缀（如「每周五」
    「每周末」「每月月初」「按月」「按年」），避免「我们每一单三天内退款」
    被误跳过。
    """
    prefix = text[: match.start("deadline")]
    return (
        prefix.endswith("每")
        or prefix.endswith("每月")
        or prefix.endswith("每个")
        or prefix.endswith("按")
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
        supported = basis is not None and amount_token_in_text(
            normalized, basis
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

    deadline_matches = []
    seen_spans: set[tuple[int, int]] = set()
    for deadline_match in (
        *_REPLY_DEADLINE_RE.finditer(content),
        *_REPLY_TRAILING_CUSTOMER_RE.finditer(content),
    ):
        if _is_periodic_match(content, deadline_match):
            continue
        span = deadline_match.span()
        if span in seen_spans:
            continue
        seen_spans.add(span)
        deadline_matches.append(deadline_match)
    deadline_matches.sort(key=lambda item: item.start())
    if deadline_matches:
        for deadline_match in deadline_matches:
            token = _normalize_deadline_digits(
                _compact(deadline_match.group("deadline"))
            )
            basis = _policy_basis(policy, "refund_deadline_basis")
            supported = (
                basis is not None
                and token
                in _normalize_deadline_digits(_compact(basis))
            )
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
            # 「退款成功后我们会通知您」「退款后…」是时间/条件从句，
            # 属流程说明，不当作已退款宣称。
            tail = content[refunded_match.end() :]
            if re.match(r"(?:之?后|以后|时)", tail):
                continue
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
        normalized_basis = (
            _normalize_deadline_digits(_compact(basis))
            if basis is not None
            else ""
        )
        supported = (
            basis is not None
            and any(word in basis for word in ("补发", "重发", "重新发货"))
            and all(token in normalized_basis for token in deadline_tokens)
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
        deadline_tokens = _deadline_tokens(content)
        normalized_basis = (
            _normalize_deadline_digits(_compact(basis))
            if basis is not None
            else ""
        )
        supported = (
            basis is not None
            and any(word in basis for word in ("赔偿", "赔付", "补偿"))
            and all(
                amount_token_in_text(token, basis)
                for token in comp_amount_tokens
            )
            and all(token in normalized_basis for token in deadline_tokens)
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
