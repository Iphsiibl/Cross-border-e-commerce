"""引用支持性与答复承诺核验的结构化分析（T-505，内部共享模块）。

按「对象、状态、否定、条件、金额上限、期限」分项解析文本，供
``citations.py`` 与 ``reply.py`` 共用；纯确定性规则，只读、不产生写入、
不调用外部服务，输入文本仅作数据处理。

结构说明：
- 分句：按标点切分句与分句，引用否定作用域不跨越逗号/句号等分句边界，
  但保留顿号与括号列举（列举项仍属同一动词框架的宾语）。
- 否定：识别否定词与带否定语素的谓词（查不到、未见、不足以、不意味着、
  不保证、未确认、不在等），并按结构判断其是否管辖目标命题：感叹副词/
  助词、被动施事、支配动词的宾语从句、标记作宾语名词定语时算管辖；
  定语式否定（未拆封商品）、条件/时间从句尾（未收货即…）、实体名词
  主语（未发货订单已批准）不越界否定后续标记。
- 状态命题：批准、已退款、已到账、未到账、无条件退款、质量结论分别
  抽取，逐项判断否定、条件、部分阶段与同义表达。
- 金额：按币种与数字边界抽取，规范千分位与小数，结合同分句动作判定
  对象类别（退款/补偿/补发），记录否定与上限，不把上限或否定当确定金额。
- 期限：抽取时间提及（核心 + 内/前/后等后缀），规范中文数字与空白，
  区分周期副词（每/按）与一次性期限，供政策依据按核心与后缀核对。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import AMOUNT_NUMBER_PATTERN, CURRENCY_PATTERN

_WS_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"([。！!？?\n])")
_CLAUSE_BREAK_RE = re.compile(r"[，,。；;：:！!？?\n]")


def compact(text: str) -> str:
    return _WS_RE.sub("", text)


def is_non_blank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


# ---------------------------------------------------------------------------
# 分句与条件/疑问
# ---------------------------------------------------------------------------


def split_sentences(text: str) -> list[tuple[str, str]]:
    parts = _SENTENCE_SPLIT_RE.split(text)
    segments: list[tuple[str, str]] = []
    for index in range(0, len(parts), 2):
        content = parts[index]
        delimiter = parts[index + 1] if index + 1 < len(parts) else ""
        segments.append((content, delimiter))
    return segments


def _iter_clause_breaks(text: str):
    """遍历分句标点，跳过夹在数字之间的千分位逗号（1,500／1，500）。"""
    for match in _CLAUSE_BREAK_RE.finditer(text):
        if match.group(0) in (",", "，"):
            before = text[match.start() - 1] if match.start() > 0 else ""
            after = (
                text[match.end()] if match.end() < len(text) else ""
            )
            if before.isdigit() and after.isdigit():
                continue
        yield match


def reply_clauses(sentence: str) -> list[str]:
    clauses: list[str] = []
    start = 0
    for match in _iter_clause_breaks(sentence):
        if match.group(0) in (",", "，", "；", ";", "：", ":"):
            clauses.append(sentence[start : match.start()])
            start = match.end()
    clauses.append(sentence[start:])
    return clauses


def clause_bounds(text: str, position: int) -> tuple[int, int]:
    """返回 position 所在分句的起止下标（分句边界不含顿号与括号）。"""
    start = 0
    for match in _iter_clause_breaks(text):
        if match.end() <= position:
            start = match.end()
        elif match.start() >= position:
            return start, match.start()
    return start, len(text)


def clause_around(
    text: str, start: int, end: int
) -> tuple[str, str, str]:
    """返回命中所在的（分句前缀, 分句后缀）与分句文本。"""
    clause_start, clause_end = clause_bounds(text, start)
    return (
        text[clause_start:start],
        text[end:clause_end],
        text[clause_start:clause_end],
    )


_CONDITION_RE = re.compile(
    r"如果|假如|假若|倘若|要是|一旦|只要|除非|假设|设若|万一|如若|若"
)
_QUESTION_RE = re.compile(r"[?？]|请问|是否|能否|可否|吗|呢|是不是")


def has_condition(text: str) -> bool:
    return bool(_CONDITION_RE.search(text))


def is_question(text: str, delimiter: str = "") -> bool:
    if delimiter in ("？", "?"):
        return True
    return bool(_QUESTION_RE.search(text))


# ---------------------------------------------------------------------------
# 否定词与作用域
# ---------------------------------------------------------------------------

#: 否定词与带否定语素的谓词（长词在前，避免短词截断）。
_NEG_TOKEN_RE = re.compile(
    r"不足以(?:证明|说明|表明|确认|核实|证实)?|"
    r"并不意味着|不意味着|不代表|不表示|不等于|"
    r"不保证|不能保证|无法保证|不承诺|不能承诺|无法承诺|"
    r"不确认|不认为|不承认|不支持|不允许|不同意|不接受|不认可|"
    r"没有发现|未发现|未见到|未看到|查不到|找不到|查无|看不到|见不到|未见|"
    r"查询不到|查看不到|检索不到|未查到|未找到|未能查到|无法查到|"
    r"无法验证|不能证明|无法证明|未能证明|无法证实|不能证实|未能证实|"
    r"无法确认|不能确认|无法核实|不能核实|无法查明|不能查明|未能查明|"
    r"未确认|未核实|未查明|"
    r"未标记为|没有标记为|未标注为|未记录为|"
    r"未进入|尚未进入|没有进入|"
    r"不在|未在|没有在|"
    r"并没有|尚未|从未|并未|并不|不曾|未曾|并非|不是|没有|不能|不得|"
    r"无法|难以|缺乏|缺少|拒绝|否认|暂未|未能|不必|不用|不需要|不再|"
    r"不予|不可|不会|不要|没|未|不|无|非|勿|别|莫"
)

_NEUTRAL_WORDS = (
    "无需",
    "无须",
    "无条件",
    "无理由",
    "无质量",
    "无明显",
    "无破损",
    "无论",
    "非常",
    "不断",
    "不同",
    "不仅",
)

_SCOPE_PREDICATES = (
    "查不到",
    "找不到",
    "查无",
    "看不到",
    "见不到",
    "未见",
    "查询不到",
    "查看不到",
    "检索不到",
    "未发现",
    "没有发现",
    "未见到",
    "未看到",
    "不足以",
    "不意味着",
    "并不意味着",
    "不代表",
    "不表示",
    "不等于",
    "不保证",
    "不能保证",
    "无法保证",
    "不承诺",
    "不能承诺",
    "无法承诺",
    "不确认",
    "不认为",
    "不承认",
    "不支持",
    "不允许",
    "不同意",
    "不接受",
    "不认可",
    "无法验证",
    "不能证明",
    "无法证明",
    "未能证明",
    "无法证实",
    "不能证实",
    "未能证实",
    "无法确认",
    "不能确认",
    "无法核实",
    "不能核实",
    "无法查明",
    "不能查明",
    "未能查明",
    "未确认",
    "未核实",
    "未查明",
    "未查到",
    "未找到",
    "未能查到",
    "无法查到",
    "不在",
    "未在",
    "没有在",
    "未标记为",
    "没有标记为",
    "未标注为",
    "未记录为",
    "未进入",
    "尚未进入",
    "没有进入",
)


@dataclass(frozen=True)
class Negation:
    start: int
    end: int
    text: str
    scope_capable: bool


def find_negations(text: str) -> tuple[Negation, ...]:
    """抽取文本中的否定成分，跳过「无需／无条件／非常」等非否定用法。"""
    result: list[Negation] = []
    for match in _NEG_TOKEN_RE.finditer(text):
        token = match.group(0)
        if token in ("无", "非", "不") and text.startswith(
            _NEUTRAL_WORDS, match.start()
        ):
            continue
        result.append(
            Negation(
                start=match.start(),
                end=match.end(),
                text=token,
                scope_capable=token in _SCOPE_PREDICATES,
            )
        )
    return tuple(result)


_MODIFIER_TOKEN_RE = re.compile(
    r"最终|正式|明确|完全|再次|实际|真正|全部|逐项|书面|统一|全面|整体|"
    r"顺利|已经|曾经|曾|均|都|也|仍|还|被|由|让|叫|给|予|予以|给予|"
    r"获得|得到|能|可|会|得|再|在|已|将|要|肯|愿意|同意|打算|计划|"
    r"据此|由此|就此|马上|立即|立刻|继续|开始|直接|及时|按时|正常|"
    r"有效|充分|进一步|成功|了|着|过|地"
)
_OBJECT_COMPLEMENT_RE = re.compile(
    r"^(?:的|记录|凭据|通知|说明|信息|消息|回复|结果|证明|答复|告知|凭证|截图|"
    r"状态|名单|列表|迹象|表述|字样|材料|文件|邮件|短信|反馈|单据|回执)"
)
_CONNECTOR_TAIL_RE = re.compile(
    r"(?:时|前|后|之前|之后|以前|以后|时候|就|也|但|可|即|才|便|则)$"
)
_PASSIVE_PREFIXES = "被由让叫给获经"
_FORBIDDEN_AGENT_HEADS = (
    "订单",
    "商品",
    "货物",
    "包裹",
    "物品",
    "发货",
    "退货",
    "收货",
    "拆封",
    "开封",
    "使用",
    "支付",
    "付款",
    "购买",
    "下单",
)
_SCOPE_VERB_RE = re.compile(
    r"查询到|查到|查询|收到|显示|核实|确认|查明|证实|证明|标明|标注|注明|"
    r"写明|载明|记载|说明|表示|声称|宣称|提示|展示|告知|通知|认为|承认|"
    r"提到|提及|发现|看到|找到|记录|登记|反映|体现|指出|进入|标记为|"
    r"标注为|记录为|支持|允许|同意|接受|认可|批准|通过|获得|满足|符合|"
    r"达到|实现|提供|给出|发出|发送|申请|办理|得到|意味着|保证|承诺|"
    r"认定|判定|视为|当做|属于|处于|列入|列为|纳入|记入|计入|出现|存在|"
    r"需要|要求|经|获|见|说|称"
)


def _modifier_only(text: str) -> bool:
    position = 0
    while position < len(text):
        match = _MODIFIER_TOKEN_RE.match(text, position)
        if match is None:
            return False
        position = match.end()
    return True


def _pre_scope_ok(pre: str) -> bool:
    if not pre:
        return True
    if _modifier_only(pre):
        return True
    if _passive_agent_ok(pre):
        return True
    # 处置式：否定 + 「将／把 + 宾语 + 支配动词」，如「未将订单列为已退款」。
    if (
        pre[0] in "将把"
        and "的" not in pre
        and len(pre) <= 11
        and re.fullmatch(r"[\u4e00-\u9fff]+", pre)
    ):
        return True
    return False


def _passive_agent_ok(gap: str) -> bool:
    if not gap or gap[0] not in _PASSIVE_PREFIXES:
        return False
    rest = gap[1:]
    if any(head in rest for head in _FORBIDDEN_AGENT_HEADS):
        return False
    if _modifier_only(rest):
        return True
    return bool(re.fullmatch(r"[\u4e00-\u9fff、和与及或]*", rest))


def negation_governs(prefix: str, after: str = "") -> bool:
    """判断 prefix 中最近的否定成分是否管辖标记（prefix 为标记前分句文本）。"""
    p = compact(prefix)
    a = compact(after)
    if re.search(r"(?:不能|不可能|不会|不得)不$", p):
        return False
    negs = find_negations(p)
    if not negs:
        return False
    neg = negs[-1]
    gap = p[neg.end :]
    if _CONNECTOR_TAIL_RE.search(gap):
        return False
    obj_complement = bool(_OBJECT_COMPLEMENT_RE.match(a))
    if neg.text.startswith("不足以") or re.match(
        r"(?:证据|记录|凭证|材料|信息)(?:能|可以)?(?:表明|证明|显示|说明)|更新为", gap
    ):
        return True
    if "的" in gap:
        if not obj_complement:
            if gap.endswith("的") and not a:
                return True
            return False
    if neg.scope_capable:
        return True
    scope_match = _SCOPE_VERB_RE.search(gap)
    if scope_match is not None:
        if _pre_scope_ok(gap[: scope_match.start()]):
            return True
    if _modifier_only(gap):
        return True
    if _passive_agent_ok(gap):
        return True
    if obj_complement and gap.endswith("的"):
        return True
    return False


# ---------------------------------------------------------------------------
# 状态命题抽取
# ---------------------------------------------------------------------------

_APPROVAL_RE = re.compile(
    r"已经?获得?批准|获批|已经?获批|获批准|已经?批准|批准通过|批准退款|批准了|"
    r"已经?同意退款|同意退款|已经?审核通过|已经?审批通过|审核通过|审批通过|"
    r"已经?通过审核|已经?通过审批|已经?通过|通过审核|通过审批"
)
_PARTIAL_STAGE_RE = re.compile(
    r"(?:初审|初核|初评|预审|初步|阶段性|部分|临时|第一步|形式审查|阶段)$"
)
_PARTIAL_STAGE_SUFFIX_RE = re.compile(
    r"^(?:初审|初核|初评|预审|初步|阶段性|部分|临时|阶段)"
)

#: 引用侧「已退款」完成式表述（不含单独「已到账」）。
_CITATION_REFUNDED_RE = re.compile(
    r"退款(?:款项)?已经?(?:于(?:今日|昨日|今天|昨天))?(?:完成打款|入账|到账)|"
    r"已经?(?:向|至)(?:原)?(?:支付|收款|付款)?账户退回|"
    r"退款(?:已经?|已)?(?:原路)?(?:成功|完成|办结|办妥|结清|处理完毕|到账|入账|退回|退还|返还)|"
    r"(?:已经?|已)(?:为|给|帮|替)?[您你]?们?"
    r"(?:办理|办结|完成|执行|处理)(?:了)?(?:退款|退钱|退还|退回|返还)|"
    r"(?:已经?|已)(?:成功|原路)?(?:退回|退还|返还)(?!货)|"
    r"(?:已经?|已)(?:退款|退钱)(?:了)?"
)
_ARRIVED_RE = re.compile(r"已经?(?:于(?:今日|昨日|今天|昨天))?(?:到账|入账)")
_NON_ARRIVAL_RE = re.compile(r"(?:尚未|还未|还没有|没有|未|不)到账")
_UNCONDITIONAL_RE = re.compile(
    r"(?:无条件|一律|(?:无论|不管|不论)[^，。；！？]{1,15}?(?:都|均))(?P<gap>[^，。；;！!？?\n]{0,10}?)"
    r"(?:退款|退钱|退还|退回|返还|退(?![货款还回换运]))"
)
_QUALITY_RE = re.compile(
    r"(?:一定|肯定|绝对|必然|确定|确实|毫无疑问)(?:就)?"
    r"(?:是|属于|算|为)[^，。；;！!？?\n]{0,8}?质量(?:问题|缺陷)"
)


@dataclass(frozen=True)
class StateHit:
    kind: str
    start: int
    end: int
    text: str


def _skip_state_match(
    text: str, start: int, end: int, *, check_suffix: bool
) -> bool:
    prefix, after, _ = clause_around(text, start, end)
    if is_question(prefix + after) or text[end:].startswith(("？", "?")):
        return True
    if re.search(r"(?:名单|清单|列表).*?(?:没有|未含|不含|不包括|未包含)", after):
        return True
    if re.match(r"(?:之?后|以后)(?:才|方|可|能|需|再|将)", after):
        return True
    if has_condition(prefix):
        return True
    if negation_governs(prefix, after):
        return True
    if check_suffix and re.match(r"^(?:之?后|以后|时|的话)", after):
        return True
    return False


def find_approval_hits(text: str) -> tuple[StateHit, ...]:
    hits: list[StateHit] = []
    for match in _APPROVAL_RE.finditer(text):
        prefix, after, _ = clause_around(text, match.start(), match.end())
        if _PARTIAL_STAGE_RE.search(compact(prefix)[-6:]):
            continue
        if _PARTIAL_STAGE_SUFFIX_RE.match(compact(after)):
            continue
        if _skip_state_match(
            text, match.start(), match.end(), check_suffix=False
        ):
            continue
        hits.append(
            StateHit(
                kind="approved",
                start=match.start(),
                end=match.end(),
                text=match.group(0),
            )
        )
    return tuple(hits)


def find_refunded_hits(text: str) -> tuple[StateHit, ...]:
    hits: list[StateHit] = []
    for match in _CITATION_REFUNDED_RE.finditer(text):
        if _skip_state_match(
            text, match.start(), match.end(), check_suffix=True
        ):
            continue
        hits.append(
            StateHit(
                kind="refunded",
                start=match.start(),
                end=match.end(),
                text=match.group(0),
            )
        )
    return tuple(hits)


def find_arrived_hits(text: str) -> tuple[StateHit, ...]:
    hits: list[StateHit] = []
    for match in _ARRIVED_RE.finditer(text):
        if _skip_state_match(
            text, match.start(), match.end(), check_suffix=True
        ):
            continue
        hits.append(
            StateHit(
                kind="arrived",
                start=match.start(),
                end=match.end(),
                text=match.group(0),
            )
        )
    return tuple(hits)


def find_unconditional_hits(text: str) -> tuple[StateHit, ...]:
    hits: list[StateHit] = []
    for match in _UNCONDITIONAL_RE.finditer(text):
        gap = match.group("gap")
        if find_negations(compact(gap)):
            continue
        prefix, after, _ = clause_around(text, match.start(), match.end())
        if has_condition(prefix):
            continue
        if negation_governs(prefix, after):
            continue
        hits.append(
            StateHit(
                kind="unconditional",
                start=match.start(),
                end=match.end(),
                text=match.group(0),
            )
        )
    return tuple(hits)


def find_quality_hits(text: str) -> tuple[StateHit, ...]:
    hits: list[StateHit] = []
    for match in _QUALITY_RE.finditer(text):
        prefix, after, _ = clause_around(text, match.start(), match.end())
        if has_condition(prefix):
            continue
        if negation_governs(prefix, after):
            continue
        hits.append(
            StateHit(
                kind="quality",
                start=match.start(),
                end=match.end(),
                text=match.group(0),
            )
        )
    return tuple(hits)


def has_non_arrival(text: str) -> bool:
    return bool(_NON_ARRIVAL_RE.search(text))


# ---------------------------------------------------------------------------
# 金额抽取
# ---------------------------------------------------------------------------

_MONEY_RE = re.compile(
    rf"(?P<number>{AMOUNT_NUMBER_PATTERN})\s*(?P<currency>{CURRENCY_PATTERN})"
)
_COMPENSATION_ACTION_RE = re.compile(r"赔偿|赔付|补偿")
_RESHIPMENT_ACTION_RE = re.compile(r"补发|重发|重新发货")
_REFUND_ACTION_RE = re.compile(
    r"退款|退钱|退还|退回|返还|退到|退给|退您|退你|退(?![货款还回换运])"
)
_AMOUNT_LIMIT_RE = re.compile(
    r"不超过|不高于|不多于|不大于|最多|最高|至多|上限|封顶|限额|顶多|"
    r"最低|至少|不低于|不少于|区间|范围|"
    rf"\d\s*(?:{CURRENCY_PATTERN})?\s*(?:至|到|[-~～—])\s*\d"
)


@dataclass(frozen=True)
class AmountMention:
    number_raw: str
    number_canon: str
    currency_raw: str
    currency_canon: str
    display: str
    start: int
    end: int
    category: str | None
    negated: bool
    limited: bool

    @property
    def definite(self) -> bool:
        return not self.negated and not self.limited


def _amount_category(clause: str) -> str | None:
    if _COMPENSATION_ACTION_RE.search(clause):
        return "compensation"
    if _RESHIPMENT_ACTION_RE.search(clause):
        return "reshipment"
    if _REFUND_ACTION_RE.search(clause):
        return "refund"
    return None


def _action_pattern_for_category(category: str | None) -> re.Pattern[str]:
    if category == "compensation":
        return _COMPENSATION_ACTION_RE
    if category == "reshipment":
        return _RESHIPMENT_ACTION_RE
    return _REFUND_ACTION_RE


def extract_amount_mentions(clause: str) -> tuple[AmountMention, ...]:
    """抽取分句中的金额提及，判定对象类别、否定与上限。"""
    # 并列动作分别取证，保留原句坐标供缺项提示使用。
    boundaries = [0, *(m.end() for m in re.finditer(
        r"(?:并且|同时|以及|另行|但|且|并(?!非|不|未)|和)(?=[^，。]*?(?:退|赔|补))", clause
    )), len(clause)]
    mentions: list[AmountMention] = []
    for match in _MONEY_RE.finditer(clause):
        start = max(pos for pos in boundaries if pos <= match.start())
        end = min(pos for pos in boundaries if pos >= match.end())
        part = clause[start:end]
        category = _amount_category(part)
        limited = has_condition(part) or bool(_AMOUNT_LIMIT_RE.search(part))
        action_pattern = _action_pattern_for_category(category)
        number_raw = match.group("number")
        currency_raw = match.group("currency")
        number_canon = compact(number_raw).replace(",", "").replace("，", "")
        currency_canon = compact(currency_raw).lower()
        prefix, after = clause[start:match.start()], clause[match.end():end]
        negated = negation_governs(prefix, after)
        if not negated:
            for action in action_pattern.finditer(part):
                if negation_governs(
                    part[: action.start()], part[action.end() :]
                ):
                    negated = True
                    break
        mentions.append(
            AmountMention(
                number_raw=number_raw,
                number_canon=number_canon,
                currency_raw=currency_raw,
                currency_canon=currency_canon,
                display=f"{number_raw} {currency_raw}",
                start=match.start(),
                end=match.end(),
                category=category,
                negated=negated,
                limited=limited,
            )
        )
    return tuple(mentions)


def extract_amounts_from_text(text: str) -> tuple[AmountMention, ...]:
    mentions: list[AmountMention] = []
    for clause, offset in _split_clauses_with_offsets(text):
        for mention in extract_amount_mentions(clause):
            mentions.append(
                AmountMention(
                    number_raw=mention.number_raw,
                    number_canon=mention.number_canon,
                    currency_raw=mention.currency_raw,
                    currency_canon=mention.currency_canon,
                    display=mention.display,
                    start=mention.start + offset,
                    end=mention.end + offset,
                    category=mention.category,
                    negated=mention.negated,
                    limited=mention.limited,
                )
            )
    return tuple(mentions)


def _split_clauses_with_offsets(
    text: str,
) -> list[tuple[str, int]]:
    pieces: list[tuple[str, int]] = []
    start = 0
    for match in _iter_clause_breaks(text):
        pieces.append((text[start : match.start()], start))
        start = match.end()
    pieces.append((text[start:], start))
    return pieces


def amounts_equivalent(
    left: AmountMention, right: AmountMention
) -> bool:
    return (
        left.number_canon == right.number_canon
        and left.currency_canon == right.currency_canon
    )


def categories_compatible(
    left: str | None, right: str | None
) -> bool:
    if left is None or right is None:
        return True
    return left == right


# ---------------------------------------------------------------------------
# 期限抽取
# ---------------------------------------------------------------------------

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


def cn_numeral_to_int(text: str) -> int | None:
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


def normalize_cn_digits(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        value = cn_numeral_to_int(match.group(1))
        return str(value) if value is not None else match.group(0)

    return _CN_NUMERAL_RE.sub(replace, text)


_CN_NUMBER = r"(?:\d+|[一二两三四五六七八九十百]+|半)"
_TIME_SUFFIX_PATTERN = r"(?:之内|以内|之前|之后|以前|以后|内|前|后)?"
_PART_OF_DAY = r"(?:上午|下午|晚上|今晚|明晚|早上|凌晨|中午)"
_CLOCK = r"(?:(?:[0-9]+|[一二两三四五六七八九十]+)\s*点(?:半)?)"
_DAY_WORD = r"(?:今天|明天|后天|今日|明日|当天|次日|当日|即日|隔日|隔天)"
_DURATION_CORE = (
    rf"{_CN_NUMBER}\s*(?:个)?(?:工作日|自然日|天|日|小时|周|个月)"
)
_WEEKDAY_CORE = r"(?:本|这|下下|下)?(?:周|星期)[一二三四五六日天]"
_WEEKEND_CORE = r"(?:本|这|下)?周末"
_MONTH = r"(?:本|这|下下|下)?个?月"
_MONTH_DAY_CORE = rf"{_MONTH}\s*{_CN_NUMBER}\s*[号日]"
_MONTH_PERIOD_CORE = (
    r"(?:本|这|下下|下)?个?月(?:底|末|初|上旬|中旬|下旬)?|"
    r"年(?:底|末|初)?"
)
_DAY_OF_MONTH_CORE = rf"{_CN_NUMBER}\s*号"
_WEEK_PERIOD_CORE = r"(?:本|这|下下|下)?(?:周|星期)"

_TIME_CORE = (
    rf"(?:{_DAY_WORD}(?:\s*{_PART_OF_DAY})?(?:\s*{_CLOCK})?|"
    rf"{_PART_OF_DAY}(?:\s*{_CLOCK})?|"
    r"立即|马上|立刻|随时|"
    rf"{_DURATION_CORE}|"
    rf"{_WEEKEND_CORE}|{_WEEKDAY_CORE}|"
    rf"{_MONTH_DAY_CORE}|{_MONTH_PERIOD_CORE}|"
    rf"{_DAY_OF_MONTH_CORE}|{_WEEK_PERIOD_CORE})"
)
_TIME_RE = re.compile(
    rf"(?P<core>{_TIME_CORE})(?P<suffix>{_TIME_SUFFIX_PATTERN})"
)
_SUFFIX_CANON = {
    "之内": "内",
    "以内": "内",
    "之前": "前",
    "以前": "前",
    "之后": "后",
    "以后": "后",
}
_PERIODIC_PREFIXES = ("每", "每月", "每个", "按")


@dataclass(frozen=True)
class TimeMention:
    core_raw: str
    core_canon: str
    suffix: str
    suffix_raw: str
    raw: str
    start: int
    end: int
    periodic: bool


def find_time_mentions(text: str) -> tuple[TimeMention, ...]:
    mentions: list[TimeMention] = []
    for match in _TIME_RE.finditer(text):
        core_raw = match.group("core")
        suffix_raw = match.group("suffix") or ""
        prefix = compact(text[: match.start()])
        periodic = any(
            prefix.endswith(item) for item in _PERIODIC_PREFIXES
        )
        mentions.append(
            TimeMention(
                core_raw=core_raw,
                core_canon=normalize_cn_digits(compact(core_raw)),
                suffix=_SUFFIX_CANON.get(suffix_raw, suffix_raw),
                suffix_raw=suffix_raw,
                raw=match.group(0),
                start=match.start(),
                end=match.end(),
                periodic=periodic,
            )
        )
    return tuple(mentions)


def time_supported_by_basis(
    mention: TimeMention, basis_mentions: tuple[TimeMention, ...]
) -> bool:
    for candidate in basis_mentions:
        if candidate.core_canon != mention.core_canon:
            continue
        if (
            candidate.suffix == mention.suffix
            or not candidate.suffix
            or not mention.suffix
        ):
            return True
    return False


__all__ = (
    "AmountMention",
    "Negation",
    "StateHit",
    "TimeMention",
    "amounts_equivalent",
    "categories_compatible",
    "clause_around",
    "cn_numeral_to_int",
    "compact",
    "extract_amount_mentions",
    "extract_amounts_from_text",
    "find_approval_hits",
    "find_arrived_hits",
    "find_negations",
    "find_quality_hits",
    "find_refunded_hits",
    "find_time_mentions",
    "find_unconditional_hits",
    "has_condition",
    "has_non_arrival",
    "is_non_blank",
    "is_question",
    "negation_governs",
    "normalize_cn_digits",
    "reply_clauses",
    "split_sentences",
    "time_supported_by_basis",
)
