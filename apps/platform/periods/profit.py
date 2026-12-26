"""FR-097。只消费已授权快照内的有效行，结算数据不参与订单利润。"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction

from finance.basis import DeductionTable
from finance.bridge import BridgeResult
from finance.bridge.cli import build_result
from finance.precision import display_percent, fraction_decimal, money_result, sum_amounts


_ORDER = {"sales": "标价销售", "discount": "折扣", "refund": "退款", "received": "已收款"}
_FEES = {"cost": "商品成本", "platform_fee": "平台费", "fulfillment_fee": "履约费", "ad_fee": "广告费"}
_RATE = {"rate": "汇率", "rate_date": "汇率日期", "rate_source": "汇率来源", "rate_version": "汇率版本"}


def _key(row):
    v = row["values"]
    return v.get("shop"), v.get("order_no"), v.get("line_no")


def _allocate(fees, orders):
    """只接受有依据、唯一对应订单行的费用。没有实账分摊规则时不拆分、不任选。"""
    counts = Counter((_key(f), f["values"].get("fee_type")) for f in fees)
    assigned = defaultdict(dict)
    unallocated = []
    for fee in fees:
        key, values = _key(fee), fee["values"]
        field = values.get("fee_type")
        if not all(key) or orders[key] != 1:
            reason = "未找到唯一的同店订单行。"
        elif field not in _FEES:
            reason = "该费用类型不在贡献利润扣费范围内。"
        elif counts[key, field] != 1:
            reason = "同订单行同类费用有多条，需复核明细。"
        elif values.get("scope") != "订单行" or not values.get("basis"):
            reason = "缺少明确的订单行费用范围或依据。"
        else:
            assigned[key][field] = fee
            continue
        unallocated.append({"id": fee["id"], "reason": reason})
    return assigned, unallocated


def _historical_rate(rows, missing):
    if not rows:
        missing.append("缺少交易日 USD/CNY 历史汇率。")
        return None
    if len(rows) != 1:
        missing.append("交易日 USD/CNY 历史汇率不唯一，请核对来源和版本。")
        return None
    values = rows[0]["values"]
    absent = [label for field, label in _RATE.items() if not values.get(field)]
    if absent:
        missing.append("缺少" + "、".join(absent))
        return None
    return {field: values[field] for field in _RATE}


def _display(amount: Decimal | None) -> str | None:
    return money_result(amount).display if amount is not None else None


def _table(table: DeductionTable | None) -> dict | None:
    if table is None:
        return None
    return {
        "title": table.title,
        "items": [
            {"field": row.field, "status": row.status.value, "amount": _display(row.amount),
             "currency": row.currency, "source": row.source, "note": row.note}
            for row in table.items
        ],
    }


def _scopes(bridge: BridgeResult, received: str | None) -> list[dict]:
    scopes = []
    for scope in bridge.basis_report.scopes:
        definition = scope.definition
        reasons, value, table = list(scope.reasons), _display(scope.value), scope.deductions
        # Q-254。明确填报的零有效，空白不能用标价和折扣推算。
        if scope.label == "净实收":
            definition = "按明确填报的已收款扣除退款，不推算已收款。"
        if not received and scope.label in ("净实收", "贡献利润（ERP 口径）"):
            value, table, reasons = None, None, ["未提供已收款，无法核实该口径。"]
        scopes.append({
            "label": scope.label, "definition": definition, "formula": scope.formula,
            "value": value, "currency": scope.currency, "reasons": reasons,
            "deduction_table": _table(table),
        })
    return scopes


def _order(row, fees, rates, unique, period):
    values = row["values"]
    day = values.get("transaction_date")
    missing = []
    result = {
        **{key: values.get(key) or "" for key in ("order_no", "line_no", "sku", "currency")},
        "net_sales": None, "contribution_profit": None, "contribution_rate": None,
        "computed": False, "missing": missing, "refs": [row["id"]], "rate": None,
        "scopes": [], "erp_comparison": None,
    }
    if not unique:
        missing.append("订单行不唯一，需复核。")
    for field, label in (("order_no", "订单号"), ("line_no", "订单行号"), ("sku", "SKU"),
                         ("quantity", "数量"), ("currency", "订单币种")):
        if not values.get(field):
            missing.append("缺少" + label)
    if not day or day[:7] != period:
        missing.append("交易日缺失或与账期不符。")
    result["refs"].extend(f["id"] for f in fees.values())
    if missing:
        return result, None

    amounts = [
        {"name": label, "value": values.get(field), "source": row["source"], "currency": values["currency"]}
        for field, label in _ORDER.items()
    ]
    exchange = None
    for field, fee in fees.items():
        v = fee["values"]
        amounts.append({"name": _FEES[field], "value": v.get("amount"), "source": fee["source"],
                        "currency": v.get("currency")})
        if field == "cost" and v.get("currency") == "CNY":
            candidates = rates[values["shop"], day]
            result["refs"].extend(r["id"] for r in candidates)
            rate = result["rate"] = _historical_rate(candidates, missing)
            if rate:
                exchange = {"rate": rate["rate"], "source": rate["rate_source"], "date": rate["rate_date"]}

    bridge = build_result({
        "as_of": day, "amounts": amounts, "exchange_rate": exchange,
        "definitions": [{"name": "管理费"}, {"name": "头程"}],
    })
    result.update(
        net_sales=bridge.net_sales_display, contribution_profit=bridge.contribution_profit_display,
        contribution_rate=bridge.contribution_rate, computed=bridge.status == "computed",
        scopes=_scopes(bridge, values.get("received")),
    )
    if not result["computed"]:
        missing.extend(bridge.stop_reasons or bridge.notes)
        return result, None
    return result, (bridge.net_sales, _exact_profit(bridge))


def _exact_profit(bridge: BridgeResult) -> Fraction:
    """ADR-0002。聚合桥已认定的分项，只将换算项还原为原额与历史汇率的精确比。"""
    conversion = bridge.cost_conversion
    if conversion.metadata is None:
        return Fraction(bridge.contribution_profit)
    total = Fraction()
    for item in bridge.bridge_items:
        amount = Fraction(item.amount)
        if item.name == "商品成本":
            amount = Fraction(conversion.original_amount) / Fraction(conversion.metadata.rate)
        total += amount if item.kind == "base" else -amount
    return total


def _summary(entries):
    valid = [entry for entry in entries if entry is not None]
    sales = sum_amounts(sale for sale, _ in valid) if valid else None
    profit = sum((amount for _, amount in valid), Fraction())
    rate = fraction_decimal(profit * 100 / Fraction(sales)) if sales is not None and sales > 0 else None
    return {
        "net_sales": _display(sales), "contribution_profit": _display(fraction_decimal(profit)) if valid else None,
        "contribution_rate": display_percent(rate) if rate is not None else None,
        "computed": len(valid), "excluded": len(entries) - len(valid), "partial": len(valid) != len(entries),
    }


def calculate(rows: list[dict], *, period: str, currency: str) -> dict:
    """一个店铺、账期和版本。首选币种只调整分组顺序，不换算订单或填补缺失币种。"""
    orders, fees = [], []
    rates = defaultdict(list)
    for row in rows:
        if row["kind"] == "orders":
            orders.append(row)
        elif row["kind"] == "fees":
            fees.append(row)
        elif row["kind"] == "rates" and row["values"].get("direction") == "USD/CNY":
            v = row["values"]
            rates[v["shop"], v.get("rate_date")].append(row)

    counts = Counter(map(_key, orders))
    assigned, unallocated = _allocate(fees, counts)
    groups, skus = defaultdict(list), defaultdict(list)
    items = []
    for row in orders:
        key = _key(row)
        item, amounts = _order(row, assigned[key], rates, counts[key] == 1, period)
        items.append(item)
        groups[item["currency"]].append(amounts)
        skus[item["currency"], item["sku"]].append(amounts)

    return {
        "groups": [{"currency": c, **_summary(groups[c])} for c in sorted(groups, key=lambda c: c != currency)],
        "skus": [{"currency": c, "sku": sku, **_summary(group)} for (c, sku), group in skus.items()],
        "orders": items,
        "unallocated": unallocated,
    }
