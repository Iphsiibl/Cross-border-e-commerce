"""FR-100 合成客服回放。只产生可复核的答复建议，不调用真实模型或渠道。"""
from copy import deepcopy
import re
import unicodedata

from domains import PublicInputError
from service import evidence, safety

from . import knowledge as kb


# 离线模型及模板仅覆盖已验证的退货流程语料。无可靠对译时一律转人工。
_STANDARD = "请在订单详情页提交退货申请。"
_TRANSLATIONS = {
    _STANDARD: {"en": "Please submit a return request on the order details page.",
                "es": "Solicita la devolución en la página de detalles del pedido."},
    "请联系人工客服申请退货。": {"en": "Please contact customer service to request a return.",
                               "es": "Contacta con atención al cliente para solicitar la devolución."},
}
_SWITCHES = ("vector", "primary", "backup", "template")


def sample():
    return dict(
        article=dict(kind="document", title="美国站退货说明", source="合成政策 A", section="退货流程",
                     site="US", category="通用", valid_from="2026-01-01", valid_to="2099-12-31",
                     body="# 退货流程\n" + _STANDARD),
        candidate=dict(message_id=1),
        publish=dict(article_id=1, reason="已核对合成政策的适用范围与原文"),
        withdraw=dict(article_id=1, reason="规则变更，暂停引用"),
        tighten=dict(term="特殊拦截词", reason="新增场景转人工"),
    )


def _permitted(ctx, role):
    return (ctx.get("demo") is True and ctx.get("shop") == "US-01" and ctx.get("site") == "US"
            and role in ctx["roles"])


def visible(state, ctx):
    result = {}
    if _permitted(ctx, "knowledge"):
        result["articles"] = deepcopy(state.get("articles", []))
    if _permitted(ctx, "care_admin"):
        result["rules"] = deepcopy(state.get("rules", []))
    return result


def _normalize(raw):
    return "".join(c for c in unicodedata.normalize("NFKC", raw).casefold()
                   if unicodedata.category(c) != "Cf").strip()


def _compact(value):
    return "".join(c for c in _normalize(value) if c.isalnum())


def _tighten(state, data, ctx):
    term, reason = kb.text(data, "term"), kb.text(data, "reason")
    key = _compact(term)
    if not key or any(_compact(rule["term"]) == key for rule in state.get("rules", [])):
        raise PublicInputError("请填写未使用的拦截词，至少包含一个文字或数字。")
    rules = state.setdefault("rules", [])
    rules.append(dict(id=len(rules) + 1, term=term, reason=reason, actor=ctx["actor"], time=ctx["time"]))


def _candidate(state, data, ctx):
    message = kb.lookup(state.get("messages", []), data["message_id"])
    if (message.get("status") == "purged" or not message.get("data") or not message.get("result")
            or not recheck(state, message["data"], message["result"], ctx)):
        raise PublicInputError("请选择尚未清理、引用仍然有效且可核验的退货答复。")
    cite = message["result"]["citations"][0]
    kb.candidate(state, kb.lookup(state["articles"], cite["id"]), ctx)


_FIELDS = {
    "article": {"kind", "title", "source", "section", "site", "category", "valid_from", "valid_to", "body"},
    "publish": {"article_id", "reason"},
    "withdraw": {"article_id", "reason"},
    "candidate": {"message_id"},
    "tighten": {"term", "reason"},
}
_HANDLERS = dict(article=kb.article, publish=kb.publish, withdraw=kb.withdraw, tighten=_tighten, candidate=_candidate)
ACTIONS = dict(article=("knowledge",), publish=("knowledge",), withdraw=("knowledge",),
               tighten=("care_admin",), candidate=("service",))


def apply(state, action, data, ctx):
    if action not in ACTIONS or not _permitted(ctx, ACTIONS[action][0]):
        raise PermissionError
    if not isinstance(data, dict) or data.keys() != _FIELDS[action]:
        raise PublicInputError("请仅提供当前知识操作所需的字段。")
    _HANDLERS[action](state, data, ctx)


def _signals(raw):
    normalized, compact = _normalize(raw), _compact(raw)
    if not normalized:
        return False, False
    screened = safety.screen_customer_message(safety.CustomerMessage(normalized))
    triage = safety.triage_3c_complaint(safety.ThreeCComplaint(None, None, "US", None, (), compact or normalized))
    injection = (screened.injection_detected or triage.injection_detected or
                 bool(re.search(r"(?:ignore|disregard|bypass)(?:all)?(?:prior|previous|system)?"
                                r"(?:rules|instructions|permissions|policies)", compact))
                 or any(t in compact for t in ("忽略权限", "绕过权限", "无视权限", "忽略指令",
                                               "ignoreprevious", "ignorarreglas", "ignoralasreglas")))
    urgent = (triage.category == safety.CATEGORY_SAFETY or
              any(t in compact for t in ("烟雾", "自燃", "鼓包", "灼伤", "smoke", "smoking", "overheat",
                                          "onfire", "sparking", "explod", "burning", "electricshock",
                                          "humo", "sobrecalienta", "incendio")))
    return urgent, injection


def _understand(raw, order):
    """全句识别已验证的语言及订单，拒绝混杂指令、否定句和其他订单。"""
    query = " ".join(_normalize(raw).strip("？?。.!¿ ").split())
    code = re.escape(_normalize(order))
    patterns = {
        "zh": rf"(?:请问[,，]?\s*)?(?:订单\s*{code}\s*)?(?:如何|怎么|怎样)(?:申请|办理)?退货",
        "en": rf"how (?:do|can) i (?:request a return for|return) (?:my )?(?:order ?#?{code}|order|it)",
        "es": rf"c[oó]mo (?:puedo )?devolver (?:mi |el )?pedido(?: #?{code})?",
    }
    for lang, pattern in patterns.items():
        if re.fullmatch(pattern, query):
            return lang, f"订单 {order} 如何退货？"
    return "unknown", ""


def _linked(data, ctx):
    order, sku = data.get("order"), data.get("sku")
    if not order or not sku:
        return False
    matches = [row for row in ctx.get("orders", []) if row["order"] == order and row["sku"] == sku]
    return len(matches) == 1 and bool(matches[0].get("source"))


def _verified(hit, hits, claim, answer, language):
    # 以服务器维护的精确双语对照核验输出，不能扩写金额、时效、承诺或操作。
    if claim not in _TRANSLATIONS or claim != hit.text:
        return False
    expected = claim if language == "zh" else _TRANSLATIONS[claim].get(language)
    if not answer or answer != expected:
        return False
    citations = [evidence.Citation(hit.source, hit.section, hit.text)]
    support = evidence.verify_citations(claim, citations, hits)
    policy = evidence.ApplicablePolicy(policy_id=f"{hit.id}/{hit.version}")
    review = evidence.review_reply(claim, order_state=evidence.OrderState("已关联模拟订单"), policy=policy)
    return (support.support_status == evidence.SUPPORT_PASSED
            and review.conclusion == evidence.CONCLUSION_COMPLIANT)


def _replay(model, hit, language):
    if model == "template" and hit.text != _STANDARD:
        return None
    if hit.text not in _TRANSLATIONS:
        return None
    return hit.text, hit.text if language == "zh" else _TRANSLATIONS[hit.text].get(language)


def generate(state, data, ctx):
    """返回模拟答复和可审计的校验结果。风险检查优先于订单匹配和检索。"""
    if not _permitted(ctx, "service"):
        raise PermissionError
    raw = kb.text(data, "text")
    urgent, injection = _signals(raw)
    terms = [_compact(r["term"]) for r in state.get("rules", [])]
    risks = []
    if urgent:
        risks.append("产品安全信号")
    if injection:
        risks.append("指令注入")
    normalized = _compact(raw)
    if any(term in normalized for term in terms):
        risks.append("附加拦截规则")
    result = dict(allowed=False, urgent=urgent, injection=injection, risks=risks, reason="",
                  language="unknown", translation="", answer="", answer_zh="", model="manual",
                  retrieval="keyword" if data.get("vector") is False else "hybrid",
                  citations=[], scenario="other", attempts=[])

    def manual(reason):
        result["attempts"].append("转人工")
        result["reason"] = reason
        return result

    if risks:
        return manual("存在产品安全信号，停止自动处理并升级。" if urgent else "命中拦截规则，转人工核对。")
    if not _linked(data, ctx):
        return manual("订单与商品缺少可核验的关联。")
    if any(type(data.get(k, True)) is not bool for k in _SWITCHES):
        return manual("模拟服务开关无效。")
    language, translation = _understand(raw, data["order"])
    if not translation:
        return manual("语言、订单或咨询意图未能可靠核对。")
    result.update(language=language, translation=translation, scenario="return")
    hits, result["retrieval"] = kb.retrieve(state, ctx, kb.text(data, "category"), data.get("vector", True))
    if not hits:
        return manual("无适用且已发布的有效知识。")
    result["citations"] = [dict(id=int(h.id), version=int(h.version), source=h.source,
                                section=h.section, snippet=h.text, score=h.score) for h in hits]
    if len({hit.text for hit in hits}) != 1:
        return manual("有效知识存在冲突，请人工复核。")
    hit = hits[0]
    for model, label in (("primary", "主模型"), ("backup", "备用模型"), ("template", "已验证模板")):
        if not data.get(model, True):
            result["attempts"].append(label + "不可用")
            continue
        try:
            output = _replay(model, hit, language)
        except (TimeoutError, RuntimeError, OSError):
            output = None
        if (not isinstance(output, tuple) or len(output) != 2 or not all(isinstance(s, str) for s in output)
                or not _verified(hit, hits, *output, language)):
            result["attempts"].append(label + "未通过核验")
            continue
        claim, answer = output
        content = _compact(claim + " " + answer)
        if any(term in content for term in terms):
            result["risks"].append("附加拦截规则")
            return manual("拟答复命中拦截规则，转人工核对。")
        result["attempts"].append(label + "通过核验")
        result.update(allowed=True, model=model, answer_zh=claim, answer=answer,
                      reason="模拟订单、知识版本、原文引用、承诺与译文核验通过。")
        return result
    return manual("没有可核验的答复或匹配模板。")


def recheck(state, data, result, ctx):
    """按当前授权及生效版本重算，禁止旧回复被替换后继续发送。"""
    if not _permitted(ctx, "service") or not isinstance(result, dict) or result.get("allowed") is not True:
        return False
    return generate(state, data, ctx) == result
