"""FR-098 采购及到货。调用方锁定店铺，将一次状态变化与账本原子保存。"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from decimal import localcontext

from finance.basis.model import to_decimal
from supply import policy
from supply.approval import DEFAULT_RELEASE_MANIFEST, PolicyVersionError
from supply.approval.release import require_registered_release
from supply.erp import DEFAULT_MASTER_SUPPLIERS


_RUN = ("buyer", "planner")
_DEMO_SUPPLIERS = (*DEFAULT_MASTER_SUPPLIERS, "S-A", "S-B")
_NODES = {"purchase_manager": "manager", "finance_review": "controller", "owner": "director"}
_RECEIVING = ("ship", "receive", "inspect", "stock", "exception", "close")
ACTIONS = {
    **{a: _RUN for a in ("draft", "revise", "submit", "execute", "verify")},
    **{a: tuple(_NODES.values()) for a in ("approve", "reject")},
    **{a: ("planner",) for a in _RECEIVING},
}


def sample() -> dict:
    shipment = {"id": 1, "shipment": "SHIP-100"}
    return {
        "draft": {"plan_id": 1, "key": "BUY-100"},
        "revise": {"id": 1, "qty": 50, "reason": "复核合成需求后调整采购量"},
        "submit": {"id": 1}, "approve": {"id": 1, "reason": "已核对合成报价与数量"},
        "reject": {"id": 1, "reason": "合成报价需复核"},
        "execute": {"id": 1, "scenario": "normal"}, "verify": {"id": 1},
        "ship": dict(shipment, qty=100, eta="2027-01-15", evidence="模拟发运凭证-1"),
        "receive": dict(shipment, qty=60, evidence="模拟收货凭证-1"),
        "inspect": dict(shipment, qty=55, evidence="模拟质检凭证-1"),
        "stock": dict(shipment, qty=55, evidence="模拟入库凭证-1"),
        "exception": dict(shipment, reason="到货延迟，保留人工复核记录", evidence="模拟异常凭证-1"),
        "close": {"id": 1, "confirm": True, "reason": "已逐批核对演示凭证与未完成数量"},
    }


def _number(value):
    if type(value) is not int or value <= 0:
        raise ValueError("单号和数量必须是正整数。")
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("请填写有效的编号、原因或凭证。")
    value.encode()
    return value.strip()


def _date(value):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("日期须为有效的年月日。")


def _scope(item, ctx):
    if (item.get("shop") != ctx["shop"] or item.get("demo") is not ctx["demo"]
            or item.get("warehouse") not in ctx["warehouses"]
            or not item.get("warehouses") or not set(item["warehouses"]).issubset(ctx["warehouses"])):
        raise PermissionError("当前身份未获采购单及计划的完整店仓授权。")


def _terms(plan, qty, ctx):
    _scope(plan, ctx)
    quote = plan.get("quote") or {}
    if (plan.get("ready") is not True or plan.get("status") != "ready"
            or quote.get("eligible") is not True or quote.get("compliant") is not True
            or not _text(quote.get("evidence"))
            or plan.get("currency") != "CNY" or quote.get("currency") != "CNY"
            or _text(plan.get("supplier")) != quote.get("supplier")
            or plan.get("valid_until") != quote.get("expires")
            or _date(plan.get("valid_until")) < ctx["time"][:10]):
        raise ValueError("计划未复核、报价与计划不符或已过期，不能采购。")
    base = _number(plan.get("qty"))
    qty = _number(qty)
    moq = quote.get("moq")
    if type(moq) is not int or moq < 0 or any(q < moq or q % _number(quote.get("carton")) for q in (base, qty)):
        raise ValueError("数量不满足起订量或整箱约束。")
    price = to_decimal(_text(plan.get("unit_cost")))
    if price < 0 or price != to_decimal(_text(quote.get("price"))):
        raise ValueError("请核对采购单价和供应商报价。")
    with localcontext() as context:
        context.prec = len(price.as_tuple().digits) + len(str(max(base, qty)))
        amount = price * qty
        if (price * base != to_decimal(_text(plan.get("amount")))
                or max(price * base, amount) > to_decimal(_text(plan.get("budget")))):
            raise ValueError("计划货值不一致或采购超过预算。")
    risk = policy.assess_risk(amount, policy.ActionType.WRITE)
    if not risk.risk_level or risk.policy_version != policy.POLICY_RELEASE.version:
        raise ValueError("采购策略或金额无效。")
    _, nodes = policy.POLICY_RELEASE.write_approvals[risk.risk_level]
    return dict(
        plan_id=plan["id"], plan_key=_text(plan.get("key")), plan_qty=base,
        shop=ctx["shop"], demo=ctx["demo"], warehouse=plan["warehouse"], warehouses=list(plan["warehouses"]),
        sku=_text(plan.get("sku")), as_of=_date(plan.get("as_of")), unit=_text(plan.get("unit")),
        supplier=plan["supplier"], currency="CNY", unit_cost=plan["unit_cost"], qty=qty,
        amount=format(amount, "f"), quote=deepcopy(quote), risk=risk.risk_level.value,
        chain=[_NODES[node.value] for node in nodes], policy_version=risk.policy_version,
    )


def _record(po, action, ctx, data, *, node="", kind="", outcome=""):
    po["events"].append({
        "action": action, "action_type": kind or action, "outcome": outcome or po["status"],
        "actor": ctx["actor"], "username": ctx["username"], "time": ctx["time"], "created_at": ctx["time"],
        "revision": po["revision"], "node": node, "warehouse": po["warehouse"], "object_ref": po["id"],
        "approval_id": po["approval_id"], "idempotency_key": po["key"], "policy_version": po["policy_version"],
        "risk_level": po["risk"], "amount": po["amount"], "qty": data.get("qty", po["qty"]),
        "shipment": data.get("shipment", ""), "reason": data.get("reason", ""),
        "evidence": data.get("evidence", ""), "receipt": po["receipt"],
    })


def _draft(orders, plan, key, ctx):
    terms = _terms(plan, plan.get("qty"), ctx)
    for old in orders:
        if old["key"] == key:
            _scope(old, ctx)
            if old["plan_id"] != plan["id"] or old["plan_qty"] != terms["qty"]:
                raise ValueError("该采购键已关联其他计划或数量。")
            return
        if (old["status"] != "rejected"
                and all(old[k] == terms[k] for k in ("shop", "warehouse", "sku", "as_of"))):
            raise ValueError("同一范围、观察日和商品已有有效采购单。")
    pk = len(orders) + 1
    po = dict(terms, id=pk, key=key, approval_id=f"AP-{pk}-1", revision=1,
              status="draft", mode="demo" if ctx["demo"] else "local", reversibility=False,
              initiator=ctx["actor"], initiator_username=ctx["username"], next_node="", receipt="",
              shipments=[], events=[], shipped=0, received=0, inspected=0, stocked=0, pending=0,
              outstanding=terms["qty"])
    _record(po, "draft", ctx, {})
    orders.append(po)


def _chain(po, ctx):
    """重验已签节点的顺序、身份和当前授权。身份切换不能把同一人变成两位审批人。"""
    authorized = ctx.get("authorized", {})
    if not set(_RUN).intersection(authorized.get(po["initiator_username"], [])):
        raise PermissionError("采购发起人的当前职责已失效。")
    people = {po["initiator"], po["initiator_username"]}
    approvals = [e for e in po["events"] if e["action"] == "approve" and e["revision"] == po["revision"]]
    for i, event in enumerate(approvals):
        identities = {event["actor"], event["username"]}
        if (i >= len(po["chain"]) or event["node"] != po["chain"][i] or people & identities
                or event["node"] not in authorized.get(event["username"], [])
                or event["approval_id"] != po["approval_id"] or event["policy_version"] != po["policy_version"]
                or event["qty"] != po["qty"] or event["amount"] != po["amount"]):
            raise PermissionError("原审批人、采购内容或节点授权已变化，请重新复核。")
        people.update(identities)
    return people, po["chain"][len(approvals):]


def _decide(po, action, data, ctx):
    if po["status"] not in ("draft", "pending", "approved") or (
            action == "approve" and po["status"] != "pending"):
        raise ValueError("当前采购单不允许该审批动作。")
    people, remaining = _chain(po, ctx)
    if action == "reject" and po["status"] != "pending":
        people = {po["initiator"], po["initiator_username"]}
        nodes = po["chain"]
    else:
        nodes = remaining[:1]
    node = next((n for n in nodes if n in ctx["roles"]), None)
    if not node or people.intersection((ctx["actor"], ctx["username"])):
        raise PermissionError("请由已授权且未参与发起或其他审批节点的人员处理。")
    if action == "reject":
        po.update(status="rejected", next_node="")
    elif len(remaining) == 1:
        po.update(status="approved", next_node="")
    else:
        po["next_node"] = remaining[1]
    _record(po, action, ctx, data, node=node)


def _execute(po, action, data, ctx):
    if action == "execute" and po["status"] in ("confirmed", "closed"):
        _record(po, action, ctx, data, kind="lookup", outcome="duplicate")
        return
    if action == "verify":
        if po["status"] != "checking" or po["attempt"]["key"] != po["key"]:
            raise ValueError("没有此原键的待查回执。")
        if po["attempt"]["scenario"] == "unknown":
            _record(po, action, ctx, data, outcome="unknown")
            return
    else:
        if po["status"] != "approved" or _chain(po, ctx)[1] or "attempt" in po:
            raise ValueError("未完成审批或已有待查写入，不可执行。")
        scenario = data["scenario"]
        if scenario not in ("normal", "timeout", "unknown", "reject") or (not po["demo"] and scenario != "normal"):
            raise ValueError("业务区只允许本地登记，模拟场景仅在演示区使用。")
        po["attempt"] = dict(key=po["key"], scenario=scenario, time=ctx["time"])
        if po["demo"] and po["supplier"] not in _DEMO_SUPPLIERS:
            po.update(status="failed", receipt="模拟拒绝，供应商不在演示主数据中")
            _record(po, action, ctx, data, kind="rejected")
            return
        if scenario in ("unknown", "timeout"):
            po["status"] = "checking"
            _record(po, action, ctx, data, kind="await_receipt")
            return
        if scenario == "reject":
            po.update(status="failed", receipt="模拟拒绝")
            _record(po, action, ctx, data, kind="rejected")
            return
    po.update(status="confirmed", receipt=f"SIM-PO-{po['id']:06d}" if po["demo"] else "")
    _record(po, action, ctx, data, kind="erp_write" if po["demo"] else "local_entry")


def _progress(po, action, data, ctx, orders):
    if po["status"] != "confirmed":
        raise ValueError("仅已执行且未关闭的采购单可登记到货。")
    if action == "close":
        if not po["demo"] or data["confirm"] is not True or po["stocked"] != po["qty"]:
            raise ValueError("仅演示单全部收货、质检及入库并人工核对后可关闭。")
        po["status"] = "closed"
        _record(po, action, ctx, data)
        return

    for order in orders:
        for event in order["events"]:
            if event["evidence"] == data["evidence"]:
                if (po["id"] == order["id"] and action == event["action"]
                        and all(event[k] == v for k, v in data.items() if k != "id")):
                    return
                raise ValueError("凭证已用于其他操作或数量不一致，请核对。")

    shipment = data["shipment"]
    batch = next((s for s in po["shipments"] if s["shipment"] == shipment), None)
    if action == "ship":
        eta = _date(data["eta"])
        if any(s["shipment"] == shipment for order in orders for s in order["shipments"]):
            raise ValueError("货件号已关联采购单，请勿重复登记。")
        if po["shipped"] + data["qty"] > po["qty"]:
            raise ValueError("累计发运数量超过订购数量。")
        batch = dict(shipment=shipment, qty=data["qty"], eta=eta, evidence=data["evidence"],
                     received=0, inspected=0, stocked=0)
        po["shipments"].append(batch)
        po["shipped"] += data["qty"]
    elif not batch:
        raise ValueError("请先关联该采购行的发运凭据。")
    elif action != "exception":
        field, limit = {"receive": ("received", "qty"), "inspect": ("inspected", "received"),
                        "stock": ("stocked", "inspected")}[action]
        if batch[field] + data["qty"] > batch[limit]:
            raise ValueError("本货件数量超过上一环节的有效凭证数量。")
        batch[field] += data["qty"]
        po[field] += data["qty"]
    po.update(outstanding=po["qty"] - po["received"], pending=po["received"] - po["inspected"])
    batch["delayed"] = batch["received"] < batch["qty"] and ctx["time"][:10] > batch["eta"]
    batch["alerts"] = []
    if batch["delayed"]:
        batch["alerts"].append("超过预计到货日仍未收齐")
    if 0 < batch["received"] < batch["qty"]:
        batch["alerts"].append("部分到货，剩余数量待核对")
    _record(po, action, ctx, data)
    po["events"][-1].update(eta=batch["eta"], alerts=list(batch["alerts"]))


def apply(state: dict, action: str, data: dict, ctx: dict) -> None:
    """所有校验通过后才替换采购单，禁止从 data 读取身份、范围或策略。"""
    if (not isinstance(action, str) or action not in ACTIONS or not isinstance(data, dict)
            or set(data) != set(sample()[action])):
        raise ValueError("请核对采购动作及字段。")
    if (not ctx.get("actor") or not ctx.get("username")
            or not set(ACTIONS[action]).intersection(ctx["roles"])):
        raise PermissionError("当前身份没有该采购职责。")
    try:
        require_registered_release(policy.POLICY_VERSION, DEFAULT_RELEASE_MANIFEST)
    except PolicyVersionError as exc:
        raise ValueError("生效采购策略未登记，禁止写入。") from exc
    if DEFAULT_RELEASE_MANIFEST[policy.POLICY_VERSION] != policy.POLICY_RELEASE:
        raise ValueError("当前采购策略与发布清单不符。")
    data = {k: (_number(v) if k in ("id", "qty", "plan_id") else v if k == "confirm" else _text(v))
            for k, v in data.items()}
    orders = state.get("purchases", [])
    if action == "draft":
        plan_id = data["plan_id"]
    else:
        original = next((p for p in orders if p["id"] == data["id"]), None)
        if not original:
            raise ValueError("采购单不存在。")
        po = deepcopy(original)
        _scope(po, ctx)
        plan_id = po["plan_id"]
    plan = next((p for p in state.get("plans", []) if p["id"] == plan_id), None)
    if not plan:
        raise ValueError("未找到已核对计划。")
    if action == "draft":
        _draft(orders, plan, data["key"], ctx)
        state["purchases"] = orders
        return
    if action in ("submit", "revise") and (po["initiator"], po["initiator_username"]) != (ctx["actor"], ctx["username"]):
        raise PermissionError("只有原发起人可以提交或修改。")
    if action in ("submit", "approve", "revise") or (action == "execute" and po["status"] == "approved"):
        if any(po[k] != v for k, v in _terms(plan, po["qty"], ctx).items()):
            raise ValueError("采购条件、计划或策略已变化，请重新核对。")
    if action == "revise":
        if po["status"] not in ("draft", "pending", "approved") or po["qty"] == data["qty"]:
            raise ValueError("请填写变更后的采购数量，已执行或在途单不得修改。")
        po.update(_terms(plan, data["qty"], ctx))
        po["revision"] += 1
        po.update(status="draft", next_node="", outstanding=po["qty"], approval_id=f"AP-{po['id']}-{po['revision']}")
        _record(po, action, ctx, data)
    elif action == "submit":
        if po["status"] != "draft":
            raise ValueError("只有草稿可提交。")
        _chain(po, ctx)
        po.update(status="pending", next_node=po["chain"][0])
        _record(po, action, ctx, data)
    elif action in ("approve", "reject"):
        _decide(po, action, data, ctx)
    elif action in ("execute", "verify"):
        _execute(po, action, data, ctx)
    else:
        _progress(po, action, data, ctx, orders)
    orders[orders.index(original)] = po
