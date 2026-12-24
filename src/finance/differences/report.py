"""差异表与原始记录回溯的人工可读文本输出。"""

from __future__ import annotations

from .model import DifferenceTable, SourceRecordTrace


def _show(value: object) -> str:
    if value is None:
        return "无"
    if isinstance(value, str) and not value.strip():
        return "无"
    return str(value)


def _confidence_text(entry) -> str:
    if entry.confidence is None:
        return "无"
    text = format(entry.confidence, "f")
    if entry.confidence_basis:
        text += f"（依据：{entry.confidence_basis}）"
    if entry.confidence_note:
        text += f"（{entry.confidence_note}）"
    return text


def render_difference_table(table: DifferenceTable) -> str:
    lines = [
        f"差异表（快照 {table.snapshot_id} | 截点 {table.cutoff} | 状态 {table.status}）",
        f"共 {len(table.entries)} 条差异，排除零差额 {table.excluded_zero_count} 条。",
    ]
    if table.stop_reasons:
        lines.append("停止原因：" + "；".join(table.stop_reasons))
    if table.required_items:
        lines.append("需补充项：" + "、".join(table.required_items))
    if table.missing_detail_note:
        lines.append("缺明细说明：" + table.missing_detail_note)
        if table.missing_details:
            detail = "；".join(
                f"{order_no}：{'、'.join(items)}"
                for order_no, items in table.missing_details
            )
            lines.append("缺明细订单明细：" + detail)
        lines.append(
            f"缺明细数量：订单 {table.missing_detail_order_count} 个，"
            f"差异条目 {table.missing_detail_entry_count} 条"
        )
    if table.required_order_scope:
        lines.append("需要补齐的订单范围：" + "、".join(table.required_order_scope))
    if table.pending_rate_orders:
        lines.append("缺费率待核对订单：" + "、".join(table.pending_rate_orders))
    if not table.entries:
        lines.append("无差异项。")
        return "\n".join(lines)

    for index, entry in enumerate(table.entries, 1):
        lines.append("")
        lines.append(
            f"[{index}] 订单 {entry.source_order_no} | 原记录 ID {entry.source_record_id} | "
            f"订单明细 {entry.order_record_id} | 结算明细 {entry.settlement_record_id}"
        )
        lines.append(
            f"    交易类型 {entry.transaction_type} | 币种 {entry.currency} | 周期 {entry.period}"
        )
        lines.append(
            f"    预期 {entry.expected_display} {entry.unit} | 实际 {entry.actual_display} {entry.unit} | "
            f"差额 {entry.difference_display} {entry.unit}"
        )
        lines.append(
            f"    费率版本 {_show(entry.rate_version)} | 标记 {_show(entry.mark)}"
        )
        if entry.missing_detail_note:
            lines.append(f"    {entry.missing_detail_note}")
        lines.append(
            f"    金额影响 {entry.impact_display} {entry.unit} | 证据完整度 {entry.evidence_completeness} | "
            f"解决期限 {_show(entry.deadline)}"
        )
        lines.append(f"    置信度 {_confidence_text(entry)}")
        lines.append("    证据来源：" + "、".join(entry.evidence_source.references))
        lines.append(f"    已证实原因：{_show(entry.confirmed_cause)}")
        lines.append(f"    待验证假设：{entry.hypothesis}")
        lines.append(f"    下一步取证：{entry.next_evidence}")
        lines.append(f"    记录键：{entry.record_key}")
        lines.append(f"    查询参数：{entry.query_string}")
    return "\n".join(lines)


def render_trace(trace: SourceRecordTrace) -> str:
    order = trace.order
    settlement = trace.settlement
    matched = trace.matched
    lines = [
        f"原始记录回溯（记录键 {trace.record_key} | 状态 已匹配）",
        f"查询参数：{trace.query_string}",
        "",
        f"订单明细：记录 ID {order.record_id} | 订单号 {_show(order.order_no)} | "
        f"交易类型 {_show(order.transaction_type)} | 币种 {_show(order.currency)} | 周期 {_show(order.period)}",
        f"    预期金额 {matched.expected_display} {matched.unit} | 费率版本 {_show(order.rate_version)} | "
        f"共同明细标识 {_show(order.detail_id)} | 费率依据 {_show(order.rate_evidence)}",
        f"结算明细：记录 ID {settlement.record_id} | 订单号 {_show(settlement.order_no)} | "
        f"交易类型 {_show(settlement.transaction_type)} | 币种 {_show(settlement.currency)} | 周期 {_show(settlement.period)}",
        f"    金额 {matched.actual_display} {matched.unit} | 符号语义 {_show(settlement.sign_semantics)} | "
        f"费率版本 {_show(settlement.rate_version)} | 共同明细标识 {_show(settlement.detail_id)} | "
        f"费率依据 {_show(settlement.rate_evidence)}",
        f"对账比较：预期 {matched.expected_display} | 实际 {matched.actual_display} | "
        f"差额 {matched.difference_display} | 费率版本 {_show(matched.rate_version)} | "
        f"标记 {_show('待核对' if matched.pending_review else None)}",
    ]
    return "\n".join(lines)
