"""演示区知识版本、按章节取证与可撤回的混合检索。"""
from datetime import date, datetime
from hashlib import sha256
import re
from zoneinfo import ZoneInfo

from domains import PublicInputError
from service import search


def text(data, key):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PublicInputError("请填写完整的知识内容与操作依据。")
    return value.strip()


def today(ctx):
    return datetime.fromisoformat(ctx["time"]).astimezone(ZoneInfo(ctx["timezone"])).date()


def _day(data, key):
    raw = text(data, key)
    try:
        value = date.fromisoformat(raw)
    except ValueError:
        raise PublicInputError("请填写有效的知识起止日期。") from None
    if value.isoformat() != raw or value.year == 9999:
        raise PublicInputError("请填写明确的知识起止日期，不能使用占位值。")
    return raw


def _section(body, section):
    # 只提取与原文章节唯一对应的 Markdown 段落，保留正文供维护人核对。
    parts = re.split(r"(?m)^#{1,6}[ \t]+([^\r\n]+)\r?$", body)
    selected = [content.strip() for title, content in zip(parts[1::2], parts[2::2]) if title.strip() == section]
    if len(selected) != 1 or not selected[0]:
        raise PublicInputError("请确认文档有且仅有一个同名 Markdown 标题，且下方有正文。")
    return selected[0]


def _key(article):
    return tuple(article[k] for k in ("kind", "site", "category", "title", "section"))


def _stamp(ctx):
    return dict(actor=ctx["actor"], time=ctx["time"])


def _draft(state, data, ctx, *, parent_id=None):
    body, section = text(data, "body"), text(data, "section")
    article = dict(id=len(state.get("articles", [])) + 1, title=text(data, "title"),
                   source=text(data, "source"), section=section, category=text(data, "category"),
                   site=ctx["site"], kind=data["kind"], status="draft", parent_id=parent_id,
                   valid_from=_day(data, "valid_from"), valid_to=_day(data, "valid_to"),
                   body=body, snippet=_section(body, section), events=[], **_stamp(ctx))
    if article["valid_from"] > article["valid_to"]:
        raise PublicInputError("知识有效期的开始日不能晚于截止日。")
    articles = state.setdefault("articles", [])
    article["version"] = 1 + max((a["version"] for a in articles if _key(a) == _key(article)), default=0)
    articles.append(article)


def article(state, data, ctx):
    if data.get("kind") != "document" or data.get("site") != ctx["site"]:
        raise PublicInputError("请使用当前站点的合成文档。工单候选须由客服提取。")
    _draft(state, data, ctx)


def lookup(rows, key):
    if type(key) is int:
        for row in rows:
            if row["id"] == key:
                return row
    raise PublicInputError("未找到可用的记录，请刷新后重试。")


def candidate(state, parent, ctx):
    if parent["parent_id"] is not None or any(a["parent_id"] == parent["id"] for a in state["articles"]):
        raise PublicInputError("该知识版本已提取过候选，请核对知识库。")
    # 候选只留已核验的标准答句与版本关联。不落客户原文或订单、工单标识。
    data = dict(kind="candidate", title="退货流程常见问答", source="脱敏工单问答", section="退货流程",
                category=parent["category"], valid_from=parent["valid_from"], valid_to=parent["valid_to"],
                body="# 退货流程\n" + parent["snippet"])
    _draft(state, data, ctx, parent_id=parent["id"])


def _event(article, action, ctx, reason):
    article["status"] = action
    article["events"].append(dict(action=action, reason=reason, **_stamp(ctx)))


def _disable(articles, item, status, ctx, reason):
    _event(item, status, ctx, reason)
    for a in articles:
        if a["parent_id"] == item["id"] and a["status"] in ("published", "draft"):
            _event(a, "withdrawn", ctx, "原始知识已失效")


def publish(state, data, ctx):
    reason = text(data, "reason")
    articles = state.get("articles", [])
    item = lookup(articles, data.get("article_id"))
    if item["status"] != "draft" or item["valid_to"] < today(ctx).isoformat():
        raise PublicInputError("仅可发布未过期的知识草稿。")
    revisions = [a for a in articles if _key(a) == _key(item)]
    if any(a["version"] > item["version"] and a["status"] != "draft" for a in revisions):
        raise PublicInputError("已有更新的知识版本，请重新核对原文。")
    for a in revisions:
        if a["status"] == "published":
            _disable(articles, a, "superseded", ctx, "新版本替代")
    _event(item, "published", ctx, reason)


def withdraw(state, data, ctx):
    articles = state.get("articles", [])
    item = lookup(articles, data.get("article_id"))
    if item["status"] != "published":
        raise PublicInputError("仅可撤回已发布的知识。")
    _disable(articles, item, "withdrawn", ctx, text(data, "reason"))


def _slice(a):
    rule = search.Rule(str(a["id"]), a["status"], a["valid_from"], a["valid_to"], a["site"],
                       a["category"], str(a["version"]), a["source"], a["snippet"], "demo")
    digest = sha256(a["snippet"].encode()).hexdigest()
    # 外层已按客服岗位和演示店隔离。复用上游限制最严的只读切片权限。
    return search.KnowledgeSlice(rule, a["title"], a["section"], search.STUDENT_ROLE, digest)


def retrieve(state, ctx, category, vector):
    scope = dict(as_of=today(ctx), region=ctx["site"], category=category, platform="demo")
    slices = []
    for article in state.get("articles", []):
        item = _slice(article)
        if search.evaluate_rule(item.rule, **scope).decision == search.RuleDecision.AVAILABLE:
            slices.append(item)

    scores = {}
    if vector and slices:
        try:
            hits = search.search_knowledge(search.KnowledgeIndex(slices), query="如何申请退货",
                                           role=search.STUDENT_ROLE, limit=search.MAX_LIMIT, **scope).hits
            scores = {hit.id: hit.score for hit in hits}
        except (search.SearchUnavailableError, RuntimeError, TimeoutError, OSError):
            vector = False

    # 关键词覆盖所有授权片段，避免向量结果截断后遗漏冲突条款。
    ranked = []
    for item in slices:
        rule = item.rule
        keywords = ("退货", "退回", "退换", "return")
        passage = f"{item.section} {rule.text}".casefold()
        matches = sum(word in passage for word in keywords)
        if not matches:
            continue
        score = scores.get(rule.rule_id, 0.0)
        hit = search.SearchHit(rule.rule_id, score, rule.source, item.title, item.section, rule.text, item.role,
                               item.sha256, rule.version, rule.status, rule.effective_from, rule.effective_to,
                               rule.region, rule.category)
        ranked.append((matches, "退货流程" in item.section, score, hit))
    ranked.sort(key=lambda row: row[:3], reverse=True)
    return [row[-1] for row in ranked], "hybrid" if vector else "keyword"
