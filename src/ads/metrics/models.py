"""广告与经营指标（FR-057～059 / T-401）的只读数据模型。

内部比率字段一律保存为小数比值（CTR 0.02 展示 2.00%，ACOS 0.125 展示
12.50%，ROAS 与 ACOS 在双方金额为正且同口径时互为倒数）。
金额与百分数展示复用 T-101 公开接口（Q-031）：ROUND_HALF_UP 保留两位，
阈值判断应使用未舍入的 Decimal 值。全部对象不可变，可安全并发只读使用。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import (
    Decimal,
    Inexact,
    MAX_EMAX,
    MIN_EMIN,
    ROUND_DOWN,
    Rounded,
    localcontext,
)
from typing import Any

from finance.precision import display_percent, money_result

RECIPROCAL_NOTE = "ROAS 与 ACOS 互为倒数（仅当双方金额为正且同口径）"
ROW_MEAN_WRONG_NOTE = "错误做法：不得对各行比率取算术平均；合计应先汇总金额再相除"
SUPPORTED_WINDOWS = (7, 14)


class AdMetricsError(ValueError):
    """广告指标计算的业务错误基类。"""


class InvalidMetricInput(AdMetricsError):
    """输入非法：负数、错误类型或无法浅析的字段，拒绝计算并说明。"""


class NotComparableError(AdMetricsError):
    """缺少共同分组的记录不能聚合成一个指标。"""


def ratio_to_percent_text(ratio: Decimal) -> str:
    """小数比值按百分数展示两位（ROUND_HALF_UP，Q-031）。"""
    with localcontext() as ctx:
        ctx.prec = max(60, len(ratio.as_tuple().digits) + 4)
        ctx.Emax, ctx.Emin = MAX_EMAX, MIN_EMIN
        ctx.rounding = ROUND_DOWN
        ctx.traps[Inexact] = ctx.traps[Rounded] = False
        percent = ratio * Decimal(100)
    return display_percent(percent)


def ratio_to_money_text(ratio: Decimal) -> str:
    """金额类比率（CPC）与倍数（ROAS）展示两位（ROUND_HALF_UP，Q-031）。"""
    return money_result(ratio).display


def metric_text(metric: str, value: Decimal | None) -> str | None:
    """按指标类型输出展示文本；null 指标输出 None，不输出 0% 或无穷大。"""
    if value is None:
        return None
    if metric in ("ctr", "cvr", "acos"):
        return ratio_to_percent_text(value)
    return ratio_to_money_text(value)


@dataclass(frozen=True)
class AdFact:
    """一行投放事实；金额字段保持原始分币整数（§14.1.4、FR-057）。"""

    impressions: int
    clicks: int
    attributed_orders: int
    spend_cents: int
    attributed_sales_cents: int
    currency: str | None = None
    attribution_window_days: int | None = None
    campaign_id: str | None = None
    business_date: date | None = None
    fact_id: str | None = None
    store_id: str | None = None
    site_id: str | None = None


@dataclass(frozen=True)
class FunnelMetrics:
    """漏斗派生指标；比率为小数比值，分母为 0 的项为 None。"""

    ctr: Decimal | None
    cpc: Decimal | None
    cvr: Decimal | None
    acos: Decimal | None
    roas: Decimal | None
    null_flag: bool
    reciprocal_note: str | None = None

    @property
    def display(self) -> dict[str, str | None]:
        return {
            "ctr": metric_text("ctr", self.ctr),
            "cpc": metric_text("cpc", self.cpc),
            "cvr": metric_text("cvr", self.cvr),
            "acos": metric_text("acos", self.acos),
            "roas": metric_text("roas", self.roas),
        }

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = dict(self.display)
        payload["null_flag"] = self.null_flag
        payload["reciprocal_note"] = self.reciprocal_note
        return payload


@dataclass(frozen=True)
class FunnelTotals:
    """聚合后的原始计数与分币金额合计。"""

    impressions: int
    clicks: int
    attributed_orders: int
    spend_cents: int
    attributed_sales_cents: int


@dataclass(frozen=True)
class MetricLine:
    """单个指标的合计、错误行均值与差值（合计 - 行均值）。"""

    metric: str
    aggregate: Decimal | None
    row_mean: Decimal | None
    difference: Decimal | None
    row_mean_is_wrong: bool = True


@dataclass(frozen=True)
class WeightedAggregate:
    """先汇总金额再相除的加权合计，以及明确标错的行均值示例。"""

    total: FunnelMetrics
    totals: FunnelTotals
    rows: tuple[FunnelMetrics, ...]
    row_mean: FunnelMetrics
    row_mean_is_wrong: bool
    row_mean_note: str
    lines: tuple[MetricLine, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total.to_dict(),
            "totals": {
                "impressions": self.totals.impressions,
                "clicks": self.totals.clicks,
                "attributed_orders": self.totals.attributed_orders,
                "spend_cents": self.totals.spend_cents,
                "attributed_sales_cents": self.totals.attributed_sales_cents,
            },
            "rows": [row.to_dict() for row in self.rows],
            "row_mean": self.row_mean.to_dict(),
            "row_mean_is_wrong": self.row_mean_is_wrong,
            "row_mean_note": self.row_mean_note,
            "lines": [
                {
                    "metric": line.metric,
                    "aggregate": metric_text(line.metric, line.aggregate),
                    "row_mean": metric_text(line.metric, line.row_mean),
                    "difference": None if line.difference is None else str(line.difference),
                    "row_mean_is_wrong": line.row_mean_is_wrong,
                }
                for line in self.lines
            ],
        }


@dataclass(frozen=True)
class GroupResult:
    """同一币种、活动、归因窗口的聚合分组。"""

    currency: str
    campaign_id: str
    attribution_window_days: int
    aggregate: WeightedAggregate
    last_business_date: date | None
    observation_cutoff: date
    attribution_mature: bool | None
    maturity_flag: str | None
    statistical_conclusion: str | None
    notes: tuple[str, ...]


@dataclass(frozen=True)
class BlockedRecord:
    """保留行号、原因与观察截点。仅在已确认属于分析范围时附原记录。"""

    index: int
    fact: AdFact | None
    reasons: tuple[str, ...]
    observation_cutoff: date

    @property
    def reason(self) -> str:
        return "；".join(self.reasons)


@dataclass(frozen=True)
class GroupedMetrics:
    """FR-059 输出：按组结果、被阻断记录与观察截点（不提供跨组合计）。"""

    groups: tuple[GroupResult, ...]
    blocked: tuple[BlockedRecord, ...]
    observation_cutoff: date


__all__ = (
    "AdFact",
    "AdMetricsError",
    "BlockedRecord",
    "FunnelMetrics",
    "FunnelTotals",
    "GroupResult",
    "GroupedMetrics",
    "InvalidMetricInput",
    "MetricLine",
    "NotComparableError",
    "RECIPROCAL_NOTE",
    "ROW_MEAN_WRONG_NOTE",
    "SUPPORTED_WINDOWS",
    "WeightedAggregate",
)
