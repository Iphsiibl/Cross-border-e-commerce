"""单笔利润桥与历史汇率复算的数据模型。

金额结果保留 Decimal 原值，展示统一按 FR-045 输出两位（ROUND_HALF_UP），
JSON 中的比率仅作展示并标注「仅展示，不用于记账」。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from finance.basis import (
    FAMILY_AGENT,
    SCOPE_CONTRIBUTION,
    BasisReport,
    DeductionTable,
)
from finance.precision import money_result

RATE_DIRECTION = "1 USD = rate CNY"
NATIVE_USD_NOTE = "原生 USD 成本，无需汇率来源与日期"
DISPLAY_ONLY_NOTE = "仅展示，不用于记账"

SCOPE_NOTE = (
    "净销售 = 标价销售 − 折扣 − 退款；"
    "贡献利润 = 净销售 − 商品成本 − 平台费 − 履约费 − 广告费；"
    "贡献率 = 贡献利润 ÷ 净销售。"
    "金额按分币整数与 Decimal 定点计算，展示两位 ROUND_HALF_UP；"
    "比率先汇总金额再相除。ERP 对照只并排展示，不替代 Agent 贡献利润。"
)

CONFIDENCE_HIGH = "可复算"
CONFIDENCE_LOW_COST = "数据不完整"
CONFIDENCE_STOPPED = "不认定"


def rate_text(rate: Decimal) -> str:
    """汇率展示：去尾零，不使用科学计数法（输入已受数量级限制）。"""
    text = format(rate, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _money_display(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return money_result(value).display


@dataclass(frozen=True)
class ExchangeRateMetadata:
    """订单保存的历史汇率元数据：方向固定 1 USD = rate CNY（FR-044）。"""

    rate: Decimal
    source: str
    date: str
    direction: str = RATE_DIRECTION

    def to_dict(self) -> dict[str, Any]:
        return {
            "rate": rate_text(self.rate),
            "direction": self.direction,
            "date": self.date,
            "source": self.source,
        }


@dataclass(frozen=True)
class CostConversion:
    """商品成本换算结果：USD 成本、元数据，或停止原因与所需补充项。"""

    ok: bool
    usd_cost: Decimal | None
    usd_cost_display: str | None
    usd_cost_cents: int | None
    currency: str | None
    original_amount: Decimal | None
    original_currency: str | None
    native_usd: bool
    metadata: ExchangeRateMetadata | None
    stop_reasons: tuple[str, ...] = ()
    required_items: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "native_usd": self.native_usd,
            "original_amount": _money_display(self.original_amount),
            "original_currency": self.original_currency,
            "usd_cost": self.usd_cost_display,
            "usd_cost_cents": self.usd_cost_cents,
            "currency": self.currency,
            "metadata": self.metadata.to_dict() if self.metadata is not None else None,
            "stop_reasons": list(self.stop_reasons),
            "required_items": list(self.required_items),
        }


@dataclass(frozen=True)
class BridgeItem:
    """利润桥的一行：标价销售（基准）或六个扣减项之一。"""

    name: str
    kind: str
    amount: Decimal | None
    display: str | None
    cents: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "amount": self.display,
            "cents": self.cents,
        }


@dataclass(frozen=True)
class ErpDifferenceComponent:
    """差额归因的组成项。"""

    name: str
    amount: Decimal
    display: str
    cents: int

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "amount": self.display}


@dataclass(frozen=True)
class ErpComparison:
    """Agent 贡献利润与本地 ERP 口径并排对照（ACC-305、Q-036）。"""

    agent_contribution_profit: Decimal
    agent_contribution_profit_display: str
    erp_contribution_profit: Decimal
    erp_contribution_profit_display: str
    difference: Decimal
    difference_display: str
    components: tuple[ErpDifferenceComponent, ...]
    assumption_note: str
    comparable: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_contribution_profit": self.agent_contribution_profit_display,
            "erp_contribution_profit": self.erp_contribution_profit_display,
            "difference": self.difference_display,
            "components": [component.to_dict() for component in self.components],
            "assumption_note": self.assumption_note,
            "comparable": self.comparable,
        }


@dataclass(frozen=True)
class RateImpact:
    """汇率变动影响：相对基准汇率的 USD 成本与贡献利润差额（ACC-307）。"""

    baseline_rate: Decimal
    current_rate: Decimal
    baseline_usd_cost: Decimal
    baseline_usd_cost_display: str
    current_usd_cost: Decimal
    current_usd_cost_display: str
    cost_difference: Decimal
    cost_difference_display: str
    profit_difference: Decimal
    profit_difference_display: str
    label: str = "汇率变动影响"

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "baseline_rate": rate_text(self.baseline_rate),
            "current_rate": rate_text(self.current_rate),
            "baseline_usd_cost": self.baseline_usd_cost_display,
            "current_usd_cost": self.current_usd_cost_display,
            "cost_difference": self.cost_difference_display,
            "profit_difference": self.profit_difference_display,
        }


@dataclass(frozen=True)
class BridgeResult:
    """单笔订单利润桥的完整结果。"""

    status: str  # computed | incomplete | stopped
    net_sales: Decimal | None
    net_sales_display: str | None
    net_sales_cents: int | None
    contribution_profit: Decimal | None
    contribution_profit_display: str | None
    contribution_profit_cents: int | None
    contribution_rate: str | None
    contribution_rate_exact: Decimal | None
    contribution_rate_json: dict[str, Any] | None
    bridge_items: tuple[BridgeItem, ...]
    cost_conversion: CostConversion
    erp_comparison: ErpComparison | None
    rate_impact: RateImpact | None
    scope_note: str
    confidence: str
    notes: tuple[str, ...]
    stop_reasons: tuple[str, ...]
    required_items: tuple[str, ...]
    as_of: str | None
    basis_report: BasisReport | None = None

    @property
    def deduction_table(self) -> DeductionTable | None:
        """取 T-102 报告的 Agent 贡献利润扣费范围表（FR-042）。"""
        if self.basis_report is None:
            return None
        for scope in self.basis_report.scopes:
            if scope.scope == SCOPE_CONTRIBUTION and scope.variant == FAMILY_AGENT:
                return scope.deductions
        return None

    def to_dict(self) -> dict[str, Any]:
        table = self.deduction_table
        return {
            "status": self.status,
            "as_of": self.as_of,
            "confidence": self.confidence,
            "scope_note": self.scope_note,
            "net_sales": self.net_sales_display,
            "net_sales_cents": self.net_sales_cents,
            "contribution_profit": self.contribution_profit_display,
            "contribution_profit_cents": self.contribution_profit_cents,
            "contribution_rate": self.contribution_rate,
            "contribution_rate_json": self.contribution_rate_json,
            "profit_bridge": [item.to_dict() for item in self.bridge_items],
            "cost_conversion": self.cost_conversion.to_dict(),
            "erp_comparison": (
                self.erp_comparison.to_dict() if self.erp_comparison is not None else None
            ),
            "rate_impact": self.rate_impact.to_dict() if self.rate_impact is not None else None,
            "notes": list(self.notes),
            "stop_reasons": list(self.stop_reasons),
            "required_items": list(self.required_items),
            "deduction_table": (
                {
                    "title": table.title,
                    "items": [
                        {
                            "field": item.field,
                            "status": item.status.value,
                            "amount": _money_display(item.amount),
                            "currency": item.currency,
                            "source": item.source,
                            "note": item.note,
                        }
                        for item in table.items
                    ],
                }
                if table is not None
                else None
            ),
        }
