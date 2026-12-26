"""FR-098 多仓补货与采购前人工复核。不执行采购或外部调用。"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from decimal import Context, Decimal
from fractions import Fraction
from math import ceil
import re

from access.scope import ControlledIdentity, Role
from supply import replenish
from supply.route import decide_approval_route
from supply.stops import StopCheckInput, StopReason, post_calculation_issues
from supply.transit import Shipment, ShipmentConflictError, TransitInputError


ACTIONS = {"plan": ("planner",), "quotes": ("buyer",), "choose": ("buyer",), "review_plan": ("planner",)}
_WAREHOUSES = ("CN", "OVERSEAS", "FBA")
_SAMPLE = "合成样例 · V1.4"
_SCORES = {"price": "price_score", "lead": "lead_score", "quality": "quality", "delivery": "delivery"}


def sample() -> dict:
    """仅限演示区。以同一补货公式独立构造 240 件和 100 件两份演练。"""
    plan = {
        "key": "demo-1", "sku": "T恤白M", "as_of": "2026-09-16", "unit": "件",
        "warehouse": "CN", "source": _SAMPLE,
        "stock": {
            "CN": {"available": 30, "locked": 8, "pending": 12, "transit": 0},
            "OVERSEAS": {"available": 40, "locked": 5, "pending": 0, "transit": 0},
            "FBA": {"available": 20, "locked": 0, "pending": 0, "transit": 65},
        },
        "sales": [dict(window_days=n, qty_sold=21*n, qty_cancelled=n, is_promo=False, complete=True)
                  for n in (30, 14, 7, 3)],
        "shipments": [
            dict(shipment_id=sid, qty=qty, eta_available=f"2026-09-{day}", confirmed=confirmed)
            for sid, qty, day, confirmed in (
                ("S1", 12, 24, True), ("S2", 8, 26, True), ("S3", 30, 27, True),
                ("S4", 15, 23, False), ("S1", 12, 24, True),
            )
        ],
        "rule": dict(lead_time_days=10, safety_days=5, moq=50, carton=12,
                     unit_cost="20", budget="10000", season="1", promotion="1"),
        "erp": dict(store="US-01", sku="T恤白M", observation_date="2026-09-16",
                    inventory_scope=replenish.INVENTORY_SCOPE_V1, unit="件",
                    quantity_sug_purchase=240, window_days=30),
    }
    small = deepcopy(plan)
    small.update(key="demo-100", sku="演练100", erp=None)
    small["stock"]["CN"]["available"] = 160
    small["rule"]["carton"] = 10
    quote = dict(supplier="S-A", currency="CNY", price="20", expires="2099-12-31",
                 moq=50, carton=10, lead=10, price_score=90, lead_score=85,
                 quality=96, delivery=95, compliant=True, evidence="合成报价、质检及履约记录 A")
    return {
        "plan": plan,
        "plan100": small,
        "quotes": dict(plan_id=1, weights=dict(price=40, lead=20, quality=20, delivery=20),
                       quotes=[quote, dict(quote, supplier="S-B", expires="2020-01-01"),
                               dict(quote, supplier="S-C", evidence="")]),
        "choose": dict(plan_id=1, supplier="S-A", reason="已核对报价、整箱和质检依据"),
        "review_plan": dict(plan_id=1, reason="已核对需求、在途抵扣和采购依据"),
    }


def _fields(data, keys, *, exact=True, nested=()):
    if not isinstance(data, dict) or data.keys() - set(keys) or (exact and set(keys) - data.keys()):
        raise ValueError("请按模板核对必填字段，禁止额外字段。")
    for field, value in data.items():
        if field not in nested and value is not None and type(value) not in (str, bool, int):
            raise ValueError("请按模板使用文本、整数或布尔值。")


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip() and "\x00" not in value


def _date(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value:
            return day
    except (ValueError, TypeError):
        pass
    raise ValueError("日期须为有效的 YYYY-MM-DD。")


def _money(value):
    # 输入只接受主单位普通十进制文本，预算和分档始终用未舍入金额。
    if isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        return Decimal(value)
    return None


def _amount(price: Decimal, qty: int) -> Decimal:
    return Context(prec=len(price.as_tuple().digits) + len(str(qty))).multiply(price, Decimal(qty))


def _audit(ctx: dict, reason: str) -> dict:
    if not _text(reason):
        raise ValueError("请补充人工核对依据。")
    return {**{name: ctx[name] for name in ("actor", "username", "time")}, "reason": reason}


def _calculate(plan, ctx):
    stock, rule = plan["stock"], plan["rule"]
    _fields(stock, _WAREHOUSES, nested=_WAREHOUSES)
    for row in stock.values():
        _fields(row, ("available", "locked", "pending", "transit"))
    _fields(rule, ("lead_time_days", "safety_days", "moq", "carton", "unit_cost", "budget", "season", "promotion"))
    season, promo = _money(rule["season"]), _money(rule["promotion"])
    if not season or not promo:
        raise ValueError("请明确填写正数季节与促销系数。")
    if not isinstance(plan["sales"], list) or not isinstance(plan["shipments"], list):
        raise ValueError("请提供销量窗口和剩余在途货件明细。")
    for row in plan["sales"]:
        _fields(row, ("window_days", "complete", "qty_sold", "qty_cancelled", "is_promo", "net_basis"), exact=False)
    sku, shop = plan["sku"], ctx["shop"]
    day = _date(plan["as_of"])
    erp = plan["erp"]
    if erp is not None:
        _fields(erp, ("store", "sku", "observation_date", "inventory_scope", "unit",
                      "quantity_sug_purchase", "window_days"), exact=False)
        if erp.get("store") and erp["store"] != shop:
            raise PermissionError("对照数据不属于当前店铺。")
    for row in plan["shipments"]:
        _fields(row, ("shipment_id", "qty", "eta_available", "confirmed"))
    if any(type(q) is not int or q < 0 for row in stock.values() for q in row.values()):
        plan.update(stop_reason="negative_inventory", message="库存缺失或不是非负整数，停止补货。")
        return
    shipments = []
    for row in plan["shipments"]:
        shipments.append(Shipment(row["shipment_id"], sku, shop, row["qty"],
                                  _date(row["eta_available"]), row["confirmed"]))
    price, budget = _money(rule["unit_cost"]), _money(rule["budget"])
    # FR-019 复用既有窗口、在途和库存校验。此步骤尚未采集供应商，合规闸门在报价时单独执行。
    result = replenish.calculate_replenishment(replenish.ReplenishmentRequest(
        identity=ControlledIdentity(ctx["username"], Role.PLANNER, {shop}),
        sku=sku, scope=shop, unit=plan["unit"], as_of=day, idempotency_key=plan["key"],
        sales_windows=[r for r in plan["sales"] if r.get("complete") is True],
        inventory=replenish.InventorySnapshot(sc_quantity_local_valid=stock["CN"]["available"],
                                              fba=stock["FBA"]["available"], snapshot_at=day),
        shipments=shipments,
        rule=replenish.ReplenishRule(rule["lead_time_days"], rule["safety_days"], rule["moq"],
                                     rule["carton"], price, budget),
    ))
    calc = result.calculation
    if not calc:
        plan.update(stop_reason=result.stop_reason.value, message=result.message)
        return
    # 配置参数适用于目标需求，不能伪造历史销量或先把日均销量取整。
    target, gap, qty, amount = calc.target_stock, calc.net_gap, calc.suggested_qty, calc.cargo_value_cny
    factor = Fraction(season) * Fraction(promo)
    if factor != 1:
        target *= factor
        gap = max(Fraction(0), target - calc.on_hand - calc.fba - calc.effective_transit)
        qty = ceil(max(gap, Fraction(calc.moq)) / calc.carton) * calc.carton if gap else 0
        amount = _amount(price, qty) if price is not None else None
    plan.update(window_days=calc.window_days, window_start=calc.window_start.isoformat(),
                window_end=calc.window_end.isoformat(), net_sales_qty=calc.net_sales_qty,
                daily_avg=str(calc.daily_avg), target_date=calc.target_date.isoformat(),
                target_stock=str(target), effective_transit=calc.effective_transit,
                net_gap=str(gap), qty=qty, amount=format(amount, "f") if amount is not None else None,
                unit_cost=rule["unit_cost"], budget=rule["budget"],
                basis="目标库存 = 日均净销量 ×（交期 + 安全天数）× 季节系数 × 促销系数。仅扣国内可用、FBA 可售和有效在途。")
    issues = post_calculation_issues(StopCheckInput(cargo_value_cny=amount, budget_cny=budget))
    if issues:
        plan.update(stop_reason=issues[0].reason.value, message=issues[0].message)
        return
    plan.update(approval_route=decide_approval_route(amount).route.value, status="calculated",
                message="仅本地建议，未提供 ERP 对照。")
    if erp is not None:
        # 对照只读手工提供的同店数据，不调用受保护的 ERP 接口，也不授予 ERP 权限。
        ref = dict(erp, observation_date=_date(erp["observation_date"]) if erp.get("observation_date") else None)
        comparison = replenish._compare_erp(ref, agent_qty=qty, selected=calc, scope=shop,
                                            sku=sku, as_of=day, unit=plan["unit"])
        plan.update(message=comparison.message, comparison=comparison.status.value)
        if comparison.review_required:
            plan["status"] = "paused"
            return
    if not qty:
        plan.update(status="zero", message="净缺口为零，不生成采购。")


def _score(row: dict, weights: dict, plan: dict, today: date) -> dict:
    _fields(row, ("supplier", "currency", "price", "expires", "moq", "carton", "lead",
                  "compliant", "evidence", *_SCORES.values()), exact=False)
    reasons = []
    if not _text(row.get("supplier")) or row.get("compliant") is not True:
        reasons.append("供应商资料缺失或合规未通过")
    if not _text(row.get("evidence")):
        reasons.append("缺报价、质检或评分依据")
    try:
        if _date(row.get("expires")) < today:
            reasons.append("报价已过期")
    except ValueError:
        reasons.append("缺有效期或日期无效")
    price = _money(row.get("price"))
    if row.get("currency") != "CNY" or price is None:
        reasons.append("报价金额无效或币种不可比")
    elif _amount(price, plan["qty"]) > Decimal(plan["budget"]):
        reasons.append("报价超过预算")
    moq, carton, lead = (row.get(field) for field in ("moq", "carton", "lead"))
    if type(moq) is not int or not 0 <= moq <= plan["qty"]:
        reasons.append("起订量不符")
    if type(carton) is not int or carton <= 0 or plan["qty"] % carton:
        reasons.append("整箱约束不符")
    if type(lead) is not int or not 0 <= lead <= plan["rule"]["lead_time_days"]:
        reasons.append("交期不符")
    if any(type(row.get(k)) is not int or not 0 <= row[k] <= 100 for k in _SCORES.values()):
        reasons.append("评分缺失或超出百分制范围")
    score = None
    if not reasons:
        points = sum(weights[key] * row[field] for key, field in _SCORES.items())
        score = f"{points // 100}.{points % 100:02d}"
    return dict(row, eligible=not reasons, reasons=reasons, score=score)


def _quotes(plan, data, ctx, today):
    if plan["status"] not in ("calculated", "quoted") and plan["stop_reason"] != "no_compliant_supplier":
        raise ValueError("只有正缺口、未暂停且尚未选定供应商的建议可比较报价。")
    weights = data["weights"]
    _fields(weights, _SCORES)
    if any(type(w) is not int or w < 0 for w in weights.values()) or sum(weights.values()) != 100:
        raise ValueError("四项权重须为非负整数且合计 100。")
    if not isinstance(data["quotes"], list):
        raise ValueError("请提供报价列表。")
    rows = [_score(row, weights, plan, today) for row in data["quotes"]]
    names = [r["supplier"] for r in rows if _text(r.get("supplier"))]
    if len(names) != len(set(names)):
        raise ValueError("供应商标识重复，无法唯一确认报价。")
    rows.sort(key=lambda r: Decimal(r["score"]) if r["eligible"] else Decimal(-1), reverse=True)
    ok = any(r["eligible"] for r in rows)
    plan.update(quotes=rows, weights=weights, status="quoted" if ok else "stopped",
                stop_reason=None if ok else StopReason.NO_COMPLIANT_SUPPLIER.value,
                message="已按权重排序，待采购员人工确认。" if ok else "无合规供应商，请核对报价。",
                scoring=_audit(ctx, "先核对硬条件，再按录入的价格、交期、质量和履约百分制得分加权。"))


def _new(state, data, ctx):
    if not isinstance(data, dict):
        raise ValueError("计划须按模板提供。")
    data.setdefault("erp", None)
    nested = ("stock", "sales", "shipments", "rule", "erp")
    _fields(data, ("key", "sku", "as_of", "warehouse", "unit", "source", *nested), nested=nested)
    if not all(_text(data[k]) for k in ("key", "sku", "unit", "source")):
        raise ValueError("请填写幂等键、SKU、单位和来源。")
    if data["warehouse"] not in _WAREHOUSES or (not ctx["demo"] and data["source"] == _SAMPLE):
        raise PermissionError("仓库或样例超出当前范围。")
    for prior in state.get("plans", []):
        if prior["key"] == data["key"]:
            if prior["shop"] != ctx["shop"] or prior["demo"] != ctx["demo"]:
                raise PermissionError("计划超出当前范围。")
            if any(prior[k] != value for k, value in data.items()):
                raise ValueError("同一幂等键的计划内容不同，请核对并使用新键复算。")
            return
    plan = dict(data, id=len(state.get("plans", [])) + 1, shop=ctx["shop"], demo=ctx["demo"],
                warehouses=list(_WAREHOUSES), status="stopped", qty=None, ready=False, stop_reason=None,
                currency="CNY", supplier=None, quote=None, quotes=[], review=None,
                created=_audit(ctx, data["source"]))
    try:
        _calculate(plan, ctx)
    except (ShipmentConflictError, TransitInputError) as exc:
        plan.update(message=str(exc))
    except OverflowError:
        raise ValueError("观察日或交期超出有效范围。") from None
    state.setdefault("plans", []).append(plan)


def apply(state: dict, action: str, data: dict, ctx: dict) -> None:
    if action not in ACTIONS:
        raise ValueError("未知补货操作。")
    if not set(ACTIONS[action]).intersection(ctx["roles"]) or not set(_WAREHOUSES).issubset(ctx["warehouses"]):
        raise PermissionError("缺少角色或三仓授权。")
    data = deepcopy(data)
    if action == "plan":
        return _new(state, data, ctx)
    _fields(data, {"quotes": ("plan_id", "weights", "quotes"), "choose": ("plan_id", "supplier", "reason"),
                   "review_plan": ("plan_id", "reason")}[action], nested=("weights", "quotes"))
    if type(data["plan_id"]) is not int:
        raise ValueError("计划编号无效。")
    plan = next((row for row in state.get("plans", []) if row["id"] == data["plan_id"]), None)
    if not plan or plan["shop"] != ctx["shop"] or plan["demo"] != ctx["demo"]:
        raise PermissionError("未找到当前范围内的计划。")
    today = _date(ctx["time"][:10])
    if action == "quotes":
        return _quotes(plan, data, ctx, today)
    evidence = _audit(ctx, data["reason"])
    if action == "choose":
        if plan["status"] != "quoted":
            raise ValueError("请先完成合规报价比较。")
        chosen = next((q for q in plan["quotes"] if q["eligible"] and q["supplier"] == data["supplier"]), None)
        if not chosen or _date(chosen["expires"]) < today:
            raise ValueError("所选报价未通过硬条件或已过期。")
        amount = _amount(Decimal(chosen["price"]), plan["qty"])
        plan.update(supplier=chosen["supplier"], quote=deepcopy(chosen), selection=evidence,
                    valid_until=chosen["expires"], status="selected", unit_cost=chosen["price"],
                    amount=format(amount, "f"), approval_route=decide_approval_route(amount).route.value,
                    message="已选报价，待计划员复核。")
    elif plan["status"] == "paused" and not plan["review"]:
        plan.update(review=evidence, message=plan["message"] + "。复核已登记，请更正后重新计算。")
    elif plan["status"] == "selected" and _date(plan["valid_until"]) >= today:
        plan.update(review=evidence, status="ready", ready=True, message="已复核，可建立待批采购单。")
    else:
        raise ValueError("请核对当前计划状态和报价有效期。")
