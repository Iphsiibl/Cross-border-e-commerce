"""把 BasisReport 渲染为人工可读文本。

ACC-302：每个利润数字都带口径前缀（订单额、净实收、贡献利润、结算之一）
并对应一张扣费范围表，不出现无前缀的「利润」。
"""

from .model import BasisReport, DeductionItem, fmt


def _render_item(item: DeductionItem) -> str:
    if item.amount is not None:
        line = f"- {item.field} {fmt(item.amount)} {item.currency} {item.status.value}"
    else:
        line = f"- {item.field} {item.status.value}"
    if item.note:
        line += f"（{item.note}）"
    return line


def render_report(report: BasisReport) -> str:
    """渲染四类口径报告文本。纯函数，无副作用。"""
    lines = ["四类金额口径报告", "================"]
    for scope in report.scopes:
        lines.append("")
        lines.append(f"【{scope.label}】")
        lines.append(f"定义：{scope.definition}")
        lines.append(f"公式：{scope.formula}")
        evidence = "、".join(scope.evidence_sources) if scope.evidence_sources else "未提供（待补）"
        lines.append(f"证据来源：{evidence}")
        if scope.value is not None:
            lines.append(f"{scope.label} {fmt(scope.value)} {scope.currency}")
        else:
            lines.append(f"{scope.label}：金额未提供（待补）")
        for reason in scope.reasons:
            lines.append(f"说明：{reason}")
        if scope.deductions is not None:
            lines.append(f"扣费范围表（{scope.deductions.title}）：")
            for item in scope.deductions.items:
                lines.append(_render_item(item))
    if report.unknown_note:
        lines.append("")
        lines.append(report.unknown_note)
    if report.pending:
        lines.append("待补清单：")
        for entry in report.pending:
            lines.append(f"- {entry}")
    return "\n".join(lines)
