"""FR-099 选品调研与人工决策。锁、工作区和幂等由 domains 统一管理。"""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json

from domains import PublicInputError
from research.config import load_config
from research.interface.samples import build_pipeline_sample, sample_keyword
from research.pipeline import run_research_pipeline
from research.score import SCORE_VERSION

from . import inputs, sources
from .sources import DATASETS, FIELDS, METHODS, day, number, price, record, stamp, text


def sample():
    keyword = sample_keyword()
    permit = dict(site="demo.example", market="US", purpose="选品调研", evidence="合成许可",
                  expires="2099-12-31", terms=True, robots=True, enabled=True, methods=list(METHODS),
                  fields=list(FIELDS + DATASETS), retention="仅标准字段", interval=1, retries=2, timeout=10)
    item = dict(product="FOUNTAIN", variant="white", spec="2L")
    offer = dict(item, price="40", currency="USD")
    product = {"@type": "Product", "sku": item["product"], "color": item["variant"], "size": item["spec"],
               "offers": {"price": "40", "priceCurrency": "USD"}}
    body = '<script type="application/ld+json">' + json.dumps(product) + '</script>'
    collect = dict(site=permit["site"], method="api", keyword=keyword, market="US", observed="2026-09-30",
                   origin="brand-A", url="https://demo.example/product", rating="高", reason="合成来源原件",
                   responses=[dict(status=200, body=json.dumps(offer))])
    run = dict(item, keyword=keyword, market="US", as_of=collect["observed"], focus="需求", scenario="five")
    return dict(
        permit=permit, collect=collect, page=dict(collect, method="page", responses=[dict(status=200, body=body)]),
        file=dict(collect, method="file", responses=[dict(status=200, body=json.dumps([offer]))]),
        manual=dict(collect, method="manual", origin="brand-B",
                    responses=[dict(status=200, body=json.dumps(dict(offer, price="42")))]),
        denied=dict(collect, responses=[dict(status=403)] + collect["responses"]),
        rate=dict(collect, responses=[dict(status=429, retry_after=5) for _ in range(5)]),
        empty=dict(collect, method="page", responses=[dict(status=200, body="<html></html>")]),
        resolve=dict(conflict_id=1, record_id=1, reason="核对原始记录后采信首份价格"),
        run=run, full=dict(run, scenario="full"), down=dict(run, scenario="down"),
        custom=dict(run, scenario="custom", site=permit["site"], rating="高", reason="已核对授权文件",
                    dataset=inputs.complete_sample()),
        decide=dict(report_id=2, decision="采纳", reason="人工核对利润与供货风险"),
        launch=dict(report_id=2, sku="A-01", date="2026-10-01", source="人工记录"),
        retrospect=dict(report_id=2, observed="2026-11-01", sales=42, price="29.99", currency="USD",
                        source="授权历史文件", notes="人工说明"),
    )


def _run(state, data, ctx):
    scenario = text(data, "scenario")
    keyword, observed = text(data, "keyword"), day(data, "as_of")
    defaults = dict(product="FOUNTAIN", variant="white", spec="2L") if scenario != "custom" else {}
    scope = dict(market="US", keyword=keyword, observed=observed, currency="USD",
                 **{k: text(defaults | data, k) for k in ("product", "variant", "spec")})
    evidence = sources.evidence(state, scope, ctx)
    if scenario == "custom":
        dataset = data.get("dataset")
        if not isinstance(dataset, dict) or not dataset or dataset.keys() - set(DATASETS):
            raise PublicInputError("请核对授权文件字段")
        permit = sources.authorized(state, data, ctx, "file", dataset)
        rating, reason = (text(data, k, required=False) for k in ("rating", "reason"))
        source = dict(site=permit["site"], permit_id=permit["id"], rating=rating, reason=reason)
        sample_data, tools = inputs.prepare(dataset, scope, permit["site"])
        if not rating or not reason:
            evidence["pending"] = True
    else:
        if not ctx["demo"]:
            raise PermissionError
        if scenario not in ("five", "down", "full") or keyword != sample_keyword():
            raise PublicInputError("演练仅支持固定样例")
        source = dict(site="合成演练", permit_id=None, rating="演练", reason="仅验证流程与评分门槛")
        dataset = None
        if scenario == "full":
            dataset = inputs.complete_sample()
            sample_data, tools = inputs.prepare(dataset, scope, source["site"])
        else:
            sample_data = build_pipeline_sample(scenario="trend_down" if scenario == "down" else "default")
            tools = None

    # 争议字段不送入利润测算。原评分器会传播缺项，报告也不会残留历史分数。
    if evidence["pending"] or evidence["price"] is not None:
        sample_data = replace(sample_data, margin=replace(
            sample_data.margin, price=None if evidence["pending"] else evidence["price"]))
    result = run_research_pipeline(keyword, "US", sample=sample_data, config=load_config({}), tools=tools)
    stages, results, missing = [], {}, []
    if evidence["pending"]:
        missing.append("价格冲突、许可失效或来源评级依据不足，待核后重新调研")
    if result.termination:
        missing.append(result.termination.basis)
    for stage in result.stages:
        item = stage.to_dict()
        output = item["result"] or {}
        results[item["key"]] = output
        explanation = item["degradation_note"] or output.get("message", "")
        if stage.status.value == "跳过" and result.termination:
            explanation = result.termination.basis
        if stage.status.value == "失败":
            missing.append(explanation)
        stages.append(dict(key=item["key"], label=item["label"], status=item["status"],
                           reason=explanation, observed=item["data_updated_at"], notes=item["notes"]))
    score, profit = results["score"], results["profit"]
    missing.extend(score.get("missing_reasons", {}).values())
    focus = text(data, "focus", required=False)
    summary = f"关注重点：{focus or '综合'}。售价和利润均为测算假设，仅供人工评审。"
    if evidence["pending"]:
        summary += missing[0]
    report = dict(
        id=len(state.get("reports", [])) + 1, as_of=observed, scenario=scenario, focus=focus,
        stages=stages, score=score.get("overall_score"), grade=score.get("grade"),
        recommendation=score.get("recommendation"), score_version=score.get("score_version", SCORE_VERSION),
        dimensions=score.get("score_breakdown", {}), missing=missing, cost=profit.get("cost"),
        profit_margin=profit.get("profit_margin_percent"), report=summary + "\n\n" + result.report,
        dataset=deepcopy(dataset), decision=None, launch=None, retrospect=None,
        **source, **scope, **stamp(ctx), **evidence,
    )
    report["price"] = profit.get("price")
    state.setdefault("reports", []).append(report)


def _decide(state, data, ctx):
    report = record(state, "reports", data.get("report_id"))
    decision = text(data, "decision")
    if decision not in ("采纳", "搁置", "补证") or report["decision"]:
        raise PublicInputError("请为未决报告选择评审结论")
    if decision == "采纳":
        if report["scenario"] == "custom":
            sources.authorized(state, report, ctx, "file", report["dataset"])
        current = sources.evidence(state, report, ctx)
        if report["pending"] or current["pending"] or current["conflict_id"] != report["conflict_id"]:
            raise PublicInputError("请先复核争议数据并生成新报告")
    report["decision"] = dict(decision=decision, reason=text(data, "reason"), **stamp(ctx))


def _launch(state, data, ctx):
    report = record(state, "reports", data.get("report_id"))
    launched = day(data, "date")
    if (report["launch"] or (report["decision"] or {}).get("decision") != "采纳"
            or launched < report["as_of"]):
        raise PublicInputError("仅可对已采纳的报告按时间顺序登记上市")
    report["launch"] = dict(sku=text(data, "sku"), date=launched, source=text(data, "source"), **stamp(ctx))


def _retrospect(state, data, ctx):
    report = record(state, "reports", data.get("report_id"))
    observed = day(data, "observed")
    if (not report["launch"] or report["retrospect"] or observed < report["launch"]["date"]
            or data.get("currency") != report["currency"]):
        raise PublicInputError("请按上市时间和同一币种录入复盘")
    actual = price(data)
    difference = None if report["price"] is None else str(Decimal(actual) - Decimal(report["price"]))
    report["retrospect"] = dict(observed=observed, sales=number(data, "sales", 0), price=actual,
                                source=text(data, "source"), notes=text(data, "notes"),
                                currency=report["currency"], price_difference=difference, **stamp(ctx))


_HANDLERS = dict(permit=sources.permit, collect=sources.collect, resolve=sources.resolve,
                 run=_run, decide=_decide, launch=_launch, retrospect=_retrospect)
ACTIONS = {action: ("operator",) for action in _HANDLERS}


def apply(state, action, data, ctx):
    if (action not in ACTIONS or "operator" not in ctx["roles"] or ctx["site"] != "US"
            or ctx["currency"] != "USD"):
        raise PermissionError
    if not isinstance(data, dict) or (action in ("permit", "collect", "run") and data.get("market") != "US"):
        raise PublicInputError("请核对美国站调研输入")
    try:
        _HANDLERS[action](state, data, ctx)
    except (KeyError, TypeError, ArithmeticError, OverflowError) as exc:
        raise PublicInputError("请核对调研数据字段和数值") from exc
