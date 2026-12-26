"""手工录入字段到 FR-042～045 的适配。预览和显式保存使用同一路径。"""
from __future__ import annotations

from datetime import date
from typing import Any

from finance.bridge.cli import build_result
from finance.precision import money_result

RULE_VERSION = "V1.1/FR-091/1"
AMOUNTS = {
    "sales": "标价销售", "discount": "折扣", "received": "已收款", "refund": "退款",
    "cost": "商品成本", "platform_fee": "平台费", "fulfillment_fee": "履约费", "ad_fee": "广告费",
}
FIELDS = frozenset(AMOUNTS) | {
    "order_id", "sku", "source_id", "as_of", "cost_currency",
    "rate", "rate_date", "rate_version", "rate_source",
}


def calculate(inputs: dict[str, str]) -> dict[str, Any]:
    """只接受表单文本，保留 CLI 的原始输出，并补充可供页面回看的口径依据。"""
    if not isinstance(inputs, dict) or inputs.keys() - FIELDS or any(
        not isinstance(value, str) or "\x00" in value for value in inputs.values()
    ):
        raise ValueError("请使用手工录入表单规定的文本字段。")
    if not all(inputs.get(key, "").strip() for key in ("order_id", "sku")):
        raise ValueError("请填写订单号和 SKU。")
    day = inputs.get("as_of", "")
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("观察日格式应为 YYYY-MM-DD。")
    amounts = [
        {"name": name, "value": inputs.get(key) or None, "source": "手工录入",
         "currency": inputs.get("cost_currency") if key == "cost" else "USD"}
        for key, name in AMOUNTS.items()
    ]
    rate = None
    if inputs.get("rate"):
        rate = {"rate": inputs["rate"], "source": inputs.get("rate_source", "").strip() or None,
                "date": inputs.get("rate_date") or None}
    bridge = build_result({"as_of": day, "amounts": amounts, "exchange_rate": rate})
    result = bridge.to_dict()
    scopes = []
    for item in bridge.basis_report.scopes:
        value = money_result(item.value).display if item.value is not None else None
        reasons = list(item.reasons)
        # Q-254 的展示只承认实填的已收款。CLI 有独立的推算能力。
        if not inputs.get("received") and item.label in ("净实收", "贡献利润（ERP 口径）"):
            value = None
            reasons = ["未提供已收款，无法核实该口径。"]
        scopes.append({
            "label": item.label, "definition": item.definition, "formula": item.formula,
            "value": value, "currency": item.currency,
            "evidence_sources": list(item.evidence_sources), "reasons": reasons,
        })
    result.update(
        scopes=scopes, missing=list(bridge.required_items), rule_version=RULE_VERSION,
        record_status="已保存" if bridge.status == "computed" else "待补",
    )
    return result
