"""FR-097 财务调查。固定同一份快照，不读取当前台账或更改复核进度。"""
from __future__ import annotations

import re
from time import monotonic
from types import MappingProxyType

from django.contrib.auth import get_user_model
from django.views.decorators.http import require_GET

from accounts.http import json_response
from imports import ledger
from periods.services import authorized_snapshot
from periods.views import endpoint


def _orders(rows, diff):
    facts = []
    for row in rows:
        v = row["values"]
        facts.append(
            f"订单行 #{row['id']}，交易日 {v.get('transaction_date') or '待补'}，"
            f"标价 {v.get('sales') or '待补'}，退款 {v.get('refund') or '待补'}，币种 {v.get('currency') or '待补'}。"
        )
    return facts


def _rates(rows, diff):
    facts = []
    for row in rows:
        v = row["values"]
        facts.append(
            f"历史汇率行 #{row['id']}，适用日 {v['rate_date']}，"
            f"每美元对应人民币 {v.get('rate') or '待补'} 元。汇率仅用于核对商品成本。"
        )
    return facts


def _settlements(rows, diff):
    return [
        f"预期行 #{rows[0]['id']}，预期 {diff['expected']} {diff['currency']}。",
        f"实际行 #{rows[1]['id']}，实际 {diff['actual']} {diff['currency']}。",
        f"实际减预期的差额为 {diff['difference']} {diff['currency']}。",
    ]


# ADR-0007。统一限定在财务域，只读、无外部副作用。每个工具只调用一次，
# 输入为当前差异和关联快照行，输出为行引用和事实。回放只能排序，不能给工具传参。
_TOOLS = MappingProxyType({"orders": _orders, "rates": _rates, "settlements": _settlements})
_REPLAY_SECONDS = 3


def _query(name, rows, diff):
    return {"tool": name, "refs": [r["id"] for r in rows], "facts": _TOOLS[name](rows, diff)}


def _plan(workspace_id, category, rate_status, replay):
    default = list(_TOOLS)
    if replay is None:
        return default

    def suggest():
        start = monotonic()
        result = replay({"category": category, "rate_status": rate_status, "tools": list(_TOOLS)})
        if monotonic() - start > _REPLAY_SECONDS:
            raise TimeoutError
        return result

    try:
        from observability.budget import invoke
        reply = invoke(workspace_id, suggest)
    except Exception:
        # 本机受控回放失败不影响原始取证，也不回显异常和模型原文。
        return default
    if type(reply) is dict and set(reply) == {"tools"}:
        names = reply["tools"]
        if (type(names) is list and len(names) == len(default)
                and all(type(name) is str for name in names) and set(names) == set(default)):
            return list(names)
    return default


def _scope(request, shop):
    # 每一步重验真实操作者、当前身份和店铺。请求对象上的用户可能早于撤权。
    current = ledger._access(request, shop)
    member = request.platform_scope.membership
    if not get_user_model().objects.filter(pk=request.user.pk, is_active=True).exists():
        raise ledger._denied()
    return current.workspace_id, current.pk, member.pk, member.revision, request.user.pk


def _related(snapshot, diff):
    rows = {r["id"]: r for r in snapshot.rows}
    pair = [rows[key] for key in diff["refs"]]
    orders = [r for r in snapshot.rows if r["kind"] == "orders" and r["values"].get("order_no") == diff["order_no"]]
    # 只追踪订单利润桥实际关联的汇率行，其他订单即使交易日相同也不借用汇率。
    rates = {}
    missing_fx = False
    for item in snapshot.profit["orders"]:
        if item["order_no"] != diff["order_no"]:
            continue
        for key in item["refs"]:
            row = rows[key]
            if row["kind"] == "rates":
                rates[key] = row
            if (row["kind"] == "fees" and row["values"].get("fee_type") == "cost"
                    and row["values"].get("currency") == "CNY" and not item["rate"]):
                missing_fx = True
    return {"orders": orders, "rates": list(rates.values()), "settlements": pair}, missing_fx


def _classify(diff, groups, missing_fx):
    refund = diff["transaction_type"] == "退款"
    category = "refund" if refund else "settlement"
    classification = "退款结算差异" if refund else "结算金额差异"
    missing = []
    checklist = ["按共同明细号和交易周期核对预期与实际结算原件。"]
    hypotheses = ["退款入账时间或扣款范围可能不同。" if refund else "结算明细的计费范围可能不同。"]
    left, right = diff["order_rate_version"], diff["settlement_rate_version"]
    if left and right and left != right:
        status = "conflict"
        missing.append("双方费率版本冲突，缺少适用版本的核对结论。")
    elif not diff["rate_version"] or not all(r["values"].get("basis") for r in groups["settlements"]):
        status = "missing"
        missing.append("费率版本或适用依据不完整。")
    else:
        status = "supplied"
    if status != "supplied":
        checklist.append("补齐双方费率表、适用时间和原始收费凭证。")
    if not groups["orders"]:
        missing.append("快照中没有对应的订单行。")
        checklist.append("补充同店同账期的原始订单行。")
    if missing_fx:
        missing.append("商品成本换算缺少完整的历史汇率依据。")
        checklist.append("核对交易日汇率、来源和版本。")
    checklist.append("由财务复核凭证及更正后的快照，再决定是否关闭差异。")
    return category, status, {
        "classification": classification, "missing": missing, "hypotheses": hypotheses, "checklist": checklist,
    }


@ledger._service
def investigate(request, shop: str, pk: int, ref: int, *, replay=None) -> dict:
    """只接受服务端注入的离线回放。HTTP 默认只走本地规则。"""
    if type(ref) is not int or not 0 < ref < 2**63:
        raise ValueError
    scope = _scope(request, shop)
    snapshot = authorized_snapshot(request, shop, pk)
    diff = next((d for d in snapshot.settlement["differences"] if d["refs"][1] == ref), None)
    if diff is None or snapshot.shop_id != scope[1]:
        raise ledger._denied()
    groups, missing_fx = _related(snapshot, diff)
    category, status, result = _classify(diff, groups, missing_fx)
    if replay is not None and _scope(request, shop) != scope:
        raise ledger._denied()
    evidence = []
    for name in _plan(scope[0], category, status, replay):
        if _scope(request, shop) != scope:
            raise ledger._denied()
        evidence.append(_query(name, groups[name], diff))
    if _scope(request, shop) != scope:
        raise ledger._denied()
    return dict(result, snapshot_id=pk, ref=ref, mode="rules", evidence=evidence)


@require_GET
@endpoint
def investigation(request, data, pk):
    if set(data) != {"shop", "ref"} or not re.fullmatch(r"[1-9][0-9]{0,18}", data["ref"]):
        raise ValueError
    response = json_response(investigate(request, data["shop"], pk, int(data["ref"])))
    response["Cache-Control"] = "private, no-store"
    return response
