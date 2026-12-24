"""把 BridgeResult 渲染为人工可读文本（FR-043/FR-044 输出）。"""

from __future__ import annotations

from finance.basis import DeductionTable
from finance.precision import money_result

from .model import (
    DISPLAY_ONLY_NOTE,
    NATIVE_USD_NOTE,
    BridgeResult,
    CostConversion,
    rate_text,
)

_STATUS_TEXT = {
    "computed": "完整计算",
    "incomplete": "关键成本缺失（部分结果）",
    "stopped": "停止（不认定）",
}


def _render_conversion(conversion: CostConversion) -> list[str]:
    lines = ["商品成本与历史汇率："]
    original = conversion.original_amount
    if original is not None:
        currency = conversion.original_currency or "币种不明"
        lines.append(f"- 原始成本：{money_result(original).display} {currency}")
    if conversion.ok and conversion.usd_cost_display is not None:
        lines.append(f"- USD 成本：{conversion.usd_cost_display} USD")
        if conversion.native_usd:
            lines.append(f"- 口径：{NATIVE_USD_NOTE}")
        elif conversion.metadata is not None:
            metadata = conversion.metadata
            lines.append(
                f"- 汇率方向：{metadata.direction}（1 USD = {rate_text(metadata.rate)} CNY）"
            )
            lines.append(f"- 汇率日期：{metadata.date}")
            lines.append(f"- 汇率来源：{metadata.source}")
    else:
        lines.append("- USD 成本：未给出（换算停止，不按 0 或 1 换算）")
    return lines


def _render_deduction_table(table: DeductionTable) -> list[str]:
    lines = [f"扣费范围表（{table.title}）："]
    for item in table.items:
        if item.amount is not None:
            currency = item.currency or "币种不明"
            line = f"- {item.field} {money_result(item.amount).display} {currency} {item.status.value}"
        else:
            line = f"- {item.field} {item.status.value}"
        if item.note:
            line += f"（{item.note}）"
        lines.append(line)
    return lines


def render_bridge_report(result: BridgeResult) -> str:
    """渲染利润桥报告文本。纯函数，无副作用。"""
    lines = ["单笔订单利润桥", "=============="]
    status_text = _STATUS_TEXT.get(result.status, result.status)
    lines.append(f"状态：{result.status}（{status_text}）")
    lines.append(f"观察日：{result.as_of if result.as_of is not None else '未提供'}")
    lines.append(f"置信度：{result.confidence}")
    lines.append(f"口径说明：{result.scope_note}")

    lines.append("")
    lines.append("利润桥（USD）：")
    for item in result.bridge_items:
        label = "基准" if item.kind == "base" else "扣减"
        if item.display is not None:
            lines.append(f"- {item.name} {item.display} USD（{label}）")
        else:
            lines.append(f"- {item.name}：未认定（不按 0 计算）")

    lines.append("")
    if result.net_sales_display is not None:
        lines.append(f"净销售：{result.net_sales_display} USD")
    else:
        lines.append("净销售：未认定")
    if result.contribution_profit_display is not None:
        lines.append(f"贡献利润：{result.contribution_profit_display} USD")
    else:
        lines.append("贡献利润：null（未认定）")
    if result.contribution_rate is not None:
        lines.append(f"贡献率：{result.contribution_rate}（{DISPLAY_ONLY_NOTE}）")
    else:
        lines.append("贡献率：null（不输出正常利润率）")

    lines.append("")
    lines.extend(_render_conversion(result.cost_conversion))

    lines.append("")
    erp = result.erp_comparison
    if erp is not None:
        lines.append("ERP 对照：")
        lines.append(f"- Agent 贡献利润：{erp.agent_contribution_profit_display} USD")
        lines.append(f"- ERP 口径贡献利润：{erp.erp_contribution_profit_display} USD")
        lines.append(f"- 差额：{erp.difference_display} USD")
        breakdown = "；".join(
            f"{component.name} {component.display} USD" for component in erp.components
        )
        lines.append(f"- 差额组成：{breakdown}")
        lines.append(f"- 说明：{erp.assumption_note}")
    else:
        lines.append("ERP 对照：未输出对照（缺少已收款或当前结果不可认定）")

    impact = result.rate_impact
    if impact is not None:
        lines.append("")
        lines.append(f"{impact.label}：")
        lines.append(
            f"- 基准汇率 1 USD = {rate_text(impact.baseline_rate)} CNY"
            f" → USD 成本 {impact.baseline_usd_cost_display}"
        )
        lines.append(
            f"- 当前汇率 1 USD = {rate_text(impact.current_rate)} CNY"
            f" → USD 成本 {impact.current_usd_cost_display}"
        )
        lines.append(f"- 成本差额（{impact.label}）：{impact.cost_difference_display} USD")
        lines.append(
            f"- 贡献利润差额（{impact.label}）：{impact.profit_difference_display} USD"
        )

    table = result.deduction_table
    if table is not None:
        lines.append("")
        lines.extend(_render_deduction_table(table))

    if result.notes:
        lines.append("")
        lines.append("说明：")
        for note in result.notes:
            lines.append(f"- {note}")
    if result.stop_reasons:
        lines.append("")
        lines.append("停止原因：")
        for reason in result.stop_reasons:
            lines.append(f"- {reason}")
    if result.required_items:
        lines.append("")
        lines.append(f"所需补充项：{'、'.join(result.required_items)}")
    return "\n".join(lines)
