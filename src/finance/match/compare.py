"""ACC-315 对账阶段并排展示 Agent 贡献利润与 ERP 销售利润汇总。

复用 T-103 的利润桥结果；差额 = ERP 销售利润汇总 − Agent 贡献利润。
按 Q-036 假设：已收款 = 标价销售 − 折扣（折后金额）时可比，
差额等于履约费 + 广告费且仅在该假设下成立；已收款无法与折后金额对齐时
标记「不可比，待核对」并说明原因，不猜测归因。
"""

from __future__ import annotations

from decimal import Decimal

from finance.bridge import BridgeResult
from finance.precision import money_result, sum_amounts

from .model import (
    INCOMPARABLE_MARK,
    BasisColumn,
    BasisComponent,
    ErpProfitSummary,
    ProfitBasisComparison,
)

AGENT_BASIS = "Agent 贡献利润"
ERP_BASIS = "ERP 销售利润汇总"


def _bridge_amount(bridge: BridgeResult, name: str) -> Decimal | None:
    for item in bridge.bridge_items:
        if item.name == name:
            return item.amount
    return None


def _component(name: str, amount: Decimal) -> BasisComponent:
    return BasisComponent(name=name, amount=amount, display=money_result(amount).display)


def compare_profit_bases(
    agent_bridge: BridgeResult,
    erp_summary: ErpProfitSummary,
    *,
    period: str,
    agent_period: str | None = None,
) -> ProfitBasisComparison:
    """优先核对来源核算周期。未提供时仅对观察日所在自然月作同月对照。"""
    if not isinstance(agent_bridge, BridgeResult):
        raise TypeError("agent_bridge 只接受 finance.bridge.BridgeResult")
    if not isinstance(erp_summary, ErpProfitSummary):
        raise TypeError("erp_summary 只接受 finance.match.ErpProfitSummary")
    if not isinstance(period, str) or not period.strip():
        raise ValueError("period 必须是非空字符串")
    if agent_period is not None and (not isinstance(agent_period, str) or not agent_period.strip()):
        raise ValueError("agent_period 必须是非空字符串")
    agent_profit = agent_bridge.contribution_profit
    erp_profit = erp_summary.sales_profit
    agent_result = money_result(agent_profit) if agent_profit is not None else None
    erp_result = money_result(erp_profit)

    components_list: list[BasisComponent] = []
    for name in ("履约费", "广告费"):
        amount = _bridge_amount(agent_bridge, name)
        if amount is not None:
            components_list.append(_component(name, amount))
    components = tuple(components_list)

    columns = (
        BasisColumn(
            basis=AGENT_BASIS,
            amount=agent_profit,
            display=agent_result.display if agent_result else None,
            cents=agent_result.cents if agent_result else None,
            currency="USD",
        ),
        BasisColumn(
            basis=ERP_BASIS,
            amount=erp_profit,
            display=erp_result.display,
            cents=erp_result.cents,
            currency=erp_summary.currency,
        ),
    )

    incomparable_reason: str | None = None
    explanation = ""
    difference = None
    difference_result = None
    cross_period = [
        f"{original} → {settled}"
        for original, settled in erp_summary.refund_periods
        if original != settled
    ]
    if agent_profit is None or agent_bridge.status != "computed":
        missing = "、".join(agent_bridge.required_items or agent_bridge.stop_reasons)
        incomparable_reason = f"Agent 利润桥未完成计算，{missing}，{INCOMPARABLE_MARK}"
    elif erp_summary.period != period:
        incomparable_reason = f"对账周期 {period} 与 ERP 周期 {erp_summary.period} 不一致，{INCOMPARABLE_MARK}"
    elif agent_period is not None and agent_period != period:
        incomparable_reason = f"Agent 核算周期 {agent_period} 与对账周期 {period} 不一致，{INCOMPARABLE_MARK}"
    elif agent_period is None and (agent_bridge.as_of or "")[:7] != period:
        incomparable_reason = (
            f"观察日 {agent_bridge.as_of or '未知'} 无法核实 Agent 核算周期为 {period}，"
            f"{INCOMPARABLE_MARK}"
        )
    elif cross_period and not (erp_summary.refund_attribution_evidence or "").strip():
        incomparable_reason = f"跨期退款 {'、'.join(cross_period)} 归属未核实，{INCOMPARABLE_MARK}"
    elif erp_summary.currency != "USD":
        incomparable_reason = (
            f"ERP 汇总币种 {erp_summary.currency} 与 Agent 口径 USD 不一致，"
            f"{INCOMPARABLE_MARK}"
        )
    else:
        price = _bridge_amount(agent_bridge, "标价销售")
        discount = _bridge_amount(agent_bridge, "折扣")
        if price is None or discount is None:
            incomparable_reason = (
                f"无法取得标价销售或折扣金额，无法计算折后金额，{INCOMPARABLE_MARK}"
            )
        else:
            discounted = sum_amounts([price, discount.copy_negate()])
            discounted_display = money_result(discounted).display
            price_display = money_result(price).display
            discount_display = money_result(discount).display
            if erp_summary.received_amount is None:
                incomparable_reason = (
                    f"未提供已收款，无法核对已收款与折后金额是否对齐，{INCOMPARABLE_MARK}"
                )
            else:
                received_display = money_result(erp_summary.received_amount).display
                if erp_summary.received_amount != discounted:
                    incomparable_reason = (
                        f"已收款 {received_display} 与折后金额 {discounted_display} 无法对齐，"
                        f"{INCOMPARABLE_MARK}"
                    )
                else:
                    difference = sum_amounts([erp_profit, agent_profit.copy_negate()])
                    difference_result = money_result(difference)
                    component_text = " + ".join(
                        f"{component.name} {component.display}" for component in components
                    )
                    base_note = (
                        f"已收款 {received_display} = 折后金额 {discounted_display}"
                        f"（标价销售 {price_display} − 折扣 {discount_display}）；"
                    )
                    if components:
                        component_total = sum_amounts(
                            [component.amount for component in components]
                        )
                        if difference == component_total:
                            explanation = (
                                f"{base_note}差额 {difference_result.display} = "
                                f"{component_text}，仅在该假设下成立；"
                                "ERP 口径未扣履约费与广告费。"
                            )
                        else:
                            explanation = (
                                f"{base_note}差额 {difference_result.display} 与 "
                                f"{component_text} 合计 "
                                f"{money_result(component_total).display} 不一致，"
                                "待核对 ERP 汇总口径。"
                            )
                    else:
                        explanation = (
                            f"{base_note}差额 {difference_result.display} 缺少费用组成项，待核对。"
                        )

    if incomparable_reason is not None:
        explanation = incomparable_reason
        comparable = False
        mark: str | None = INCOMPARABLE_MARK
    else:
        comparable = True
        mark = "待核对" if "待核对" in explanation else None

    return ProfitBasisComparison(
        period=period,
        currency=erp_summary.currency,
        columns=columns,
        agent_profit=agent_profit,
        agent_profit_display=agent_result.display if agent_result else None,
        agent_profit_cents=agent_result.cents if agent_result else None,
        erp_profit=erp_profit,
        erp_profit_display=erp_result.display,
        erp_profit_cents=erp_result.cents,
        difference=difference,
        difference_display=difference_result.display if difference_result else None,
        difference_cents=difference_result.cents if difference_result else None,
        comparable=comparable,
        mark=mark,
        explanation=explanation,
        components=components,
        refund_periods=erp_summary.refund_periods,
    )
