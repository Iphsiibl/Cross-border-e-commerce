"""FR-099。只处理授权报表和人工实验记录，无广告账户客户端。"""
from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from access.scope import ControlledIdentity, Role
from ads.metrics import AdFact, AdScope, aggregate_facts, group_facts
from ads.proposals import (
    AdActionType, AdProposalService, L2_APPROVAL_NODE, ProposalRequest,
    SampleInfo, SearchTermClaimRequest, evaluate_search_term_claim,
)
from domains import PublicInputError
from finance.basis.model import to_decimal
from finance.precision import display_percent, money_result, parse_cents, ratio_meets_threshold, ratio_percent


ACTIONS = {"report": ("operator",), "propose": ("operator",), "decide": ("ads_lead",), "record": ("operator",)}
_LEVELS = ("group", "keyword", "term", "sku")
_ROW = {"shop", "campaign", *_LEVELS, "date", "currency", "window", "impressions", "clicks", "orders",
        "spend", "sales", "total_sales"}


def sample():
    def report(first, last, cutoff, amounts):
        return dict(source="演示广告明细", start=first, end=last, cutoff=cutoff, rows=[
            dict(shop="US-01", campaign="活动 A", group="广告组 A", keyword="桌灯", term="阅读桌灯",
                 sku="A-01", date=day, currency="USD", window=7, impressions=1000, clicks=40,
                 orders=5, spend=spend, sales=sales, total_sales="200")
            for day, spend, sales in zip((first, last), amounts, ("100", "150"), strict=True)
        ])

    proposal = dict(report_id=1, group_id=1, variable="bid", before="0.50", after="0.45",
                    why="核对降低单次竞价后花费占比与订单变化", start="2026-11-10", end="2026-11-11",
                    stop_acos="25", rollback="停止实验，人工恢复原竞价并复核流量", snapshot_id=None, plan_id=None)
    return {
        "report": report("2026-11-01", "2026-11-02", "2026-11-09", ("10", "30")),
        "propose": proposal,
        "decide": dict(id=1, approve=True, reason="已核对观察范围、停止线与回退依据"),
        "after": report("2026-11-10", "2026-11-11", "2026-11-18", ("30", "45")),
        "record": dict(proposal_id=1, report_id=2, group_id=1, operation="人工演练单次竞价调整",
                       promotion=True, interference="同期促销", note="逐日对照报表，保留干扰项"),
        "linked_report": report("2026-11-01", "2026-11-30", "2026-12-07", ("10", "30")),
        "linked_propose": dict(proposal, snapshot_id=1, plan_id=1, start="2026-12-08", end="2027-01-06"),
    }


def _text(value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise PublicInputError("请补齐有效的文本和原始依据。")
    value.encode()
    return value.strip()


def _date(value):
    day = date.fromisoformat(_text(value))
    if day.isoformat() != value:
        raise PublicInputError("日期应为 YYYY-MM-DD。")
    return day


def _get(rows, pk):
    if type(pk) is not int or not 1 <= pk <= len(rows) or rows[pk - 1]["id"] != pk:
        raise PublicInputError("未找到对应的记录。")
    return rows[pk - 1]


def _cents(value):
    try:
        amount = to_decimal(_text(value))
        cents = money_result(amount).cents
        if amount >= 0 and parse_cents(cents).exact == amount:
            return cents
    except (ValueError, ArithmeticError):
        pass
    raise PublicInputError("广告金额须为可精确换算为分的非负主单位文本。")


def _identity(ctx, *, lead=False):
    # 复用旧建议服务的 RUN 与 L2 节点。仅在已验明广告岗位后构造，不向平台授予采购权限。
    return ControlledIdentity(identity_id=ctx["username"], role=Role.BUYER if lead else Role.PLANNER,
                              stores=frozenset({ctx["shop"]}),
                              approver_nodes=frozenset({L2_APPROVAL_NODE}) if lead else frozenset())


def _fact(row, i, ctx):
    if not isinstance(row, dict) or row.keys() - _ROW:
        raise PublicInputError("广告报表含未识别的字段。")
    if row.get("shop") != ctx["shop"]:
        raise PermissionError("请仅提交当前授权店铺的报表。")
    for key in ("campaign", "currency", *_LEVELS):
        row[key] = _text(row[key]) if row.get(key) not in (None, "") else ""
    if row["currency"] and not re.fullmatch("[A-Z]{3}", row["currency"]):
        raise PublicInputError("币种格式不正确。")
    if any(type(row.get(k)) is not int or row[k] < 0 for k in ("impressions", "clicks", "orders")):
        raise PublicInputError("广告计数须为非负整数。")
    if row.get("total_sales") not in (None, ""):
        _cents(row["total_sales"])
    return AdFact(
        impressions=row["impressions"], clicks=row["clicks"], attributed_orders=row["orders"],
        spend_cents=_cents(row.get("spend")), attributed_sales_cents=_cents(row.get("sales")),
        currency=row["currency"], attribution_window_days=row.get("window"), campaign_id=row["campaign"],
        business_date=_date(row["date"]) if row.get("date") else None, fact_id=str(i),
        store_id=ctx["shop"], site_id=ctx["site"],
    )


def _metrics(rows, refs, aggregate):
    totals = aggregate.totals
    # total_sales 是每行独立且同范围的销售额。缺一行即不推算总销售。
    sales = [rows[i - 1].get("total_sales") for i in refs]
    total = sum(_cents(s) for s in sales) if all(sales) else None
    tacos = ratio_percent(Decimal(totals.spend_cents), Decimal(total)) if total else None
    return dict(
        refs=refs, impressions=totals.impressions, clicks=totals.clicks, orders=totals.attributed_orders,
        spend=money_result(parse_cents(totals.spend_cents)).display,
        sales=money_result(parse_cents(totals.attributed_sales_cents)).display,
        tacos=display_percent(tacos) if tacos is not None else None, **aggregate.total.display,
    )


def _drill(rows, facts, refs, mature, ctx):
    levels = defaultdict(list)
    for i in refs:
        row = rows[i - 1]
        path = []
        for key in _LEVELS:
            if row[key]:
                path.append(row[key])
                levels[key, tuple(path)].append(i)
    result = []
    for (level, path), ids in levels.items():
        metrics = _metrics(rows, ids, aggregate_facts(facts[i - 1] for i in ids))
        row = dict(level=level, label=" / ".join(path), notes=[], **metrics)
        if level == "term":
            sample_info = SampleInfo(row["clicks"], row["orders"], mature)
            decision = evaluate_search_term_claim(
                SearchTermClaimRequest(path[-1], sample_info), actor=_identity(ctx),
            )
            if decision.rejected:
                row["notes"] = [decision.reason, decision.alternative]
        result.append(row)
    return result


def _unique(rows, refs, blocked):
    """同日同活动同窗下，汇总行和细分行不得重复计入。缺少层级时只保留可核对的粒度。"""
    by_day = defaultdict(list)
    seen = set()
    for i in refs:
        row = rows[i - 1]
        signature = tuple(row.get(key) for key in sorted(_ROW))
        if signature in seen:
            blocked.append({"line": i, "reason": "该行与已有投放事实完全相同，待核对来源。"})
            continue
        seen.add(signature)
        by_day[row["date"]].append((i, tuple(k for k in _LEVELS if row[k])))
    included = []
    for items in by_day.values():
        # 同一粒度可有多条独立事实。不可互相细分的两种报表不能相加。
        dimensions = max((keys for _, keys in items), key=len)
        ambiguous = any(not set(keys).issubset(dimensions) for _, keys in items)
        for i, keys in items:
            if ambiguous or keys != dimensions:
                blocked.append({"line": i, "reason": "同日广告层级重叠或口径不明，不重复累计。"})
            else:
                included.append(i)
    return sorted(included)


def _report(data, ctx):
    rows = data["rows"]
    if not isinstance(rows, list) or not rows:
        raise PublicInputError("请提供逐行广告报表。")
    try:
        zone = ZoneInfo(ctx["timezone"])
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        zone = None
    scope = AdScope(ctx["shop"], ctx["site"], _date(data["start"]), _date(data["end"]), zone)
    cutoff = _date(data["cutoff"])
    now = datetime.fromisoformat(ctx["time"])
    if cutoff >= (now.astimezone(zone) if zone else now).date() or cutoff < scope.end:
        raise PublicInputError("截点需覆盖报表结束日，且必须是站点已结束的业务日。")
    facts = [_fact(row, i, ctx) for i, row in enumerate(rows, 1)]
    grouped = group_facts(facts, cutoff, scope=scope)
    blocked = [{"line": row.index + 1, "reason": "。".join(row.reasons)} for row in grouped.blocked]
    excluded = {item["line"] for item in blocked}
    indices = defaultdict(list)
    for i, f in enumerate(facts, 1):
        if i not in excluded:
            indices[f.currency, f.campaign_id, f.attribution_window_days].append(i)

    groups = []
    for group in grouped.groups:
        key = group.currency, group.campaign_id, group.attribution_window_days
        refs = _unique(rows, indices[key], blocked)
        if not refs:
            continue
        aggregate = aggregate_facts(facts[i - 1] for i in refs)
        metrics = _metrics(rows, refs, aggregate)
        mature = group.attribution_mature is True
        notes = list(group.notes)
        if metrics["tacos"] is None:
            notes.append("同范围总销售缺失或为零，不计算 TACOS。")
        if any(not rows[i - 1][k] for i in refs for k in _LEVELS):
            notes.append("部分细分字段缺失，仅展示有依据的层级。")
        drill = _drill(rows, facts, refs, mature, ctx)
        if any(d["notes"] for d in drill):
            notes.append("部分搜索词样本不足，继续观察并设置预算上限。风险约束，非统计结论。")
        notes.append("平台归因并不证明因果增量。")
        skus = {rows[i - 1]["sku"] for i in refs}
        groups.append(dict(
            id=len(groups) + 1, campaign=key[1], currency=key[0], window=key[2], mature=mature,
            sku=skus.pop() if len(skus) == 1 else "", notes=notes, drill=drill,
            row_mean=aggregate.row_mean.display, row_mean_note=aggregate.row_mean_note,
            comparison=aggregate.to_dict()["lines"], **metrics,
        ))
    return dict(data, source=_text(data["source"]), groups=groups, blocked=blocked,
                shop=ctx["shop"], site=ctx["site"], timezone=ctx["timezone"])


def _links(data, report, group, ctx):
    start, end = _date(report["start"]), _date(report["end"])
    for key, resource in (("snapshot_id", "profits"), ("plan_id", "inventory")):
        pk = data[key]
        if pk is None:
            continue
        candidates = [row for row in ctx.get("links", {}).get(resource, [])
                      if row[key] == pk and row["sku"] == group["sku"]]
        if key == "snapshot_id":
            candidates = [r for r in candidates if r["currency"] == group["currency"]
                          and r["period"] == start.strftime("%Y-%m") == end.strftime("%Y-%m")
                          and start.day == 1 and end.day == monthrange(end.year, end.month)[1]]
        else:
            candidates = [r for r in candidates if r["as_of"] == report["end"]]
        if type(pk) is not int or not group["sku"] or len(candidates) != 1:
            raise PermissionError("关联来源未授权或 SKU、日期、币种范围不一致。")


def _sheet(item, shop):
    service = AdProposalService()
    request = ProposalRequest(
        question="核对该活动的单变量实验", action_type=item["variable"], target=item["campaign"],
        why=item["why"], change=f"{item['variable']} 从 {item['before']} 调至 {item['after']}",
        observation_period=f"{item['start']} 至 {item['end']}",
        stop_or_rollback_evidence=f"ACOS 达到 {item['stop_acos']}% 时停止。{item['rollback']}",
        attribution_window_days=item["window"], currency=item["currency"],
    )
    return service, service.create_proposal(request, initiator=_identity(dict(shop=shop, username=item["username"])))


def _proposal(state, data, ctx):
    baseline = _get(state.get("reports", []), data["report_id"])
    group = _get(baseline["groups"], data["group_id"])
    if not group["mature"] or group["acos"] is None:
        raise PublicInputError("归因未成熟或缺少可比 ACOS，请先补证。")
    if _date(data["start"]) <= _date(baseline["cutoff"]) or _date(data["end"]) < _date(data["start"]):
        raise PublicInputError("观察期须在基准截点之后。")
    variable = AdActionType(data["variable"])
    if variable == AdActionType.NEGATIVE_KEYWORD:
        term = _text(data["after"])
        matching = [r for r in group["drill"] if r["level"] == "term"
                    and baseline["rows"][r["refs"][0] - 1]["term"] == term]
        if data["before"] != "" or len(matching) != 1 or matching[0]["notes"]:
            raise PublicInputError("否定词须为一条有足够样本和唯一依据的搜索词。")
    elif _cents(data["before"]) == _cents(data["after"]):
        raise PublicInputError("请填写单一、不同的调整前后值。")
    if to_decimal(_text(data["stop_acos"])) <= 0:
        raise PublicInputError("请填写有效的 ACOS 停止线。")
    _links(data, baseline, group, ctx)
    proposal = dict(data, actor=ctx["actor"], username=ctx["username"], campaign=group["campaign"],
                    sku=group["sku"], currency=group["currency"], window=group["window"],
                    why=_text(data["why"]), rollback=_text(data["rollback"]),
                    status="pending", reviewer="", reason="")
    _, sheet = _sheet(proposal, ctx["shop"])
    return dict(proposal, level=sheet.level, change=sheet.change, guidance=sheet.stop_or_rollback_evidence)


def _decide(state, data, ctx):
    item = _get(state.get("proposals", []), data["id"])
    if item["status"] != "pending" or type(data["approve"]) is not bool:
        raise PublicInputError("请确认未审批的建议。")
    if {item["actor"], item["username"]}.intersection((ctx["actor"], ctx["username"])):
        raise PermissionError("发起人不得自审。")
    if data["approve"]:
        service, proposal = _sheet(item, ctx["shop"])
        result = service.approve_proposal(proposal.proposal_id, approver=_identity(ctx, lead=True))
        if not result.approved:
            raise PermissionError("需要独立的广告负责人审批。")
    item.update(status="approved" if data["approve"] else "rejected", reviewer=ctx["username"],
                reviewer_actor=ctx["actor"], review_time=ctx["time"], reason=_text(data["reason"]))


def _dimensions(report, group):
    return {tuple(report["rows"][i - 1][k] for k in _LEVELS) for i in group["refs"]}


def _record(state, data):
    item = _get(state.get("proposals", []), data["proposal_id"])
    if item["status"] != "approved" or any(e["proposal_id"] == item["id"] for e in state.get("experiments", [])):
        raise PublicInputError("仅可对已批准且未复盘的建议登记一次人工实验。")
    base = _get(state["reports"], item["report_id"])
    before = _get(base["groups"], item["group_id"])
    report = _get(state["reports"], data["report_id"])
    after = _get(report["groups"], data["group_id"])
    days = {report["rows"][i - 1]["date"] for i in after["refs"]}
    if (not after["mature"] or any(report[k] != item[k] for k in ("start", "end"))
            or len(days) != (_date(item["end"]) - _date(item["start"])).days + 1
            or any(before[k] != after[k] for k in ("window", "currency", "campaign"))
            or _dimensions(base, before) != _dimensions(report, after)
            or any(base[k] != report[k] for k in ("shop", "site", "timezone"))):
        raise PublicInputError("请提供同一范围、归因已成熟且覆盖观察期的后续报表。")
    if type(data["promotion"]) is not bool:
        raise PublicInputError("请确认是否发生促销。")
    interference = _text(data["interference"]) if data["interference"] != "" else ""
    stop = ratio_meets_threshold(to_decimal(after["spend"]), to_decimal(after["sales"]), to_decimal(item["stop_acos"]))
    conclusion = ("存在促销或其他干扰，不可归因于单一改动。" if data["promotion"] or interference
                  else "前后报表仅供人工比较，不证明因果增量。")
    if stop is None:
        conclusion += "归因销售为零，停止线不可判断，需补证。"
    return dict(data, operation=_text(data["operation"]), interference=interference, note=_text(data["note"]),
                baseline_acos=before["acos"], observed_acos=after["acos"], stop=stop,
                start=item["start"], end=item["end"], conclusion=conclusion, rollback=item["rollback"])


def apply(state: dict, action: str, data: dict, ctx: dict) -> None:
    if not isinstance(action, str) or action not in ACTIONS or not set(ctx["roles"]).intersection(ACTIONS[action]):
        raise PermissionError("当前广告岗位无权执行该操作。")
    if not isinstance(data, dict) or data.keys() != sample()[action].keys():
        raise PublicInputError("请仅提供本次广告操作需要的字段。")
    data = deepcopy(data)
    if action == "decide":
        _decide(state, data, ctx)
        return
    if action == "report":
        key, result = "reports", _report(data, ctx)
    elif action == "propose":
        key, result = "proposals", _proposal(state, data, ctx)
    else:
        key, result = "experiments", _record(state, data)
    rows = state.setdefault(key, [])
    result.update(id=len(rows) + 1, actor=ctx["actor"], username=ctx["username"], time=ctx["time"])
    rows.append(result)
