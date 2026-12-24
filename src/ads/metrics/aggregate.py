"""多行投放事实的加权聚合（FR-058 / ACC-034、ACC-402）。

合计指标先汇总计数与金额再相除；同时输出各行比率算术平均值作为
错误做法示例，并逐指标给出「合计 - 行均值」差值。
只有同币种、同活动、同归因窗口的记录才能聚合成一个合计。
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from typing import Iterable

from finance.precision import fraction_decimal

from .funnel import funnel_metrics, funnel_ratios, validate_inputs
from .models import (
    ROW_MEAN_WRONG_NOTE,
    SUPPORTED_WINDOWS,
    AdFact,
    FunnelTotals,
    InvalidMetricInput,
    MetricLine,
    NotComparableError,
    WeightedAggregate,
)

def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise NotComparableError(f"不能聚合：{label}缺失或无效")
    return value


def _normalize_window(value: object) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value not in SUPPORTED_WINDOWS
    ):
        raise NotComparableError("不能聚合：归因窗口缺失或不受支持（仅支持 7、14 天）")
    return value


def _validate_common_group(facts: tuple[AdFact, ...]) -> None:
    for attr, label in (("store_id", "店铺"), ("site_id", "站点")):
        if len({_require_text(getattr(fact, attr), label) for fact in facts}) > 1:
            raise NotComparableError(f"不能聚合：{label}不一致")
    if any(type(fact.business_date) is not date for fact in facts):
        raise NotComparableError("不能聚合：业务日期缺失或无效")
    currencies = [_require_text(fact.currency, "币种").strip() for fact in facts]
    if len(set(currencies)) > 1:
        raise NotComparableError(
            "不能聚合：币种不一致（" + "、".join(sorted(set(currencies))) + "）"
        )

    windows = [_normalize_window(fact.attribution_window_days) for fact in facts]
    if len(set(windows)) > 1:
        raise NotComparableError(
            "不能聚合：归因窗口不一致（" + "、".join(map(str, sorted(set(windows)))) + "）"
        )

    campaigns = [_require_text(fact.campaign_id, "活动") for fact in facts]
    if len(set(campaigns)) > 1:
        raise NotComparableError("不能聚合：活动不一致")


def validate_fact_metrics(fact: object) -> None:
    """校验一行投放事实的数值字段（负数或非法类型立即拒绝）。"""
    if not isinstance(fact, AdFact):
        raise InvalidMetricInput("输入非法：投放事实类型无效")
    validate_inputs(
        fact.impressions,
        fact.clicks,
        fact.attributed_orders,
        fact.spend_cents,
        fact.attributed_sales_cents,
    )


def _mean(values: list[Fraction | None]) -> Fraction | None:
    known = [value for value in values if value is not None]
    if len(known) != len(values):
        return None
    return sum(known, Fraction(0)) / len(known)


def _aggregate_validated(facts: tuple[AdFact, ...]) -> WeightedAggregate:
    totals = FunnelTotals(
        impressions=sum(fact.impressions for fact in facts),
        clicks=sum(fact.clicks for fact in facts),
        attributed_orders=sum(fact.attributed_orders for fact in facts),
        spend_cents=sum(fact.spend_cents for fact in facts),
        attributed_sales_cents=sum(fact.attributed_sales_cents for fact in facts),
    )
    totals_ratios = funnel_ratios(
        totals.impressions, totals.clicks, totals.attributed_orders,
        totals.spend_cents, totals.attributed_sales_cents,
    )
    row_ratios = [
        funnel_ratios(
            fact.impressions, fact.clicks, fact.attributed_orders,
            fact.spend_cents, fact.attributed_sales_cents,
        )
        for fact in facts
    ]

    mean_ratios = {name: _mean([row[name] for row in row_ratios]) for name in totals_ratios}
    total = funnel_metrics(totals_ratios)
    row_mean = funnel_metrics(mean_ratios, announce_reciprocal=False)
    lines = []
    for name, ratio in totals_ratios.items():
        mean = mean_ratios[name]
        difference = fraction_decimal(ratio - mean) if ratio is not None and mean is not None else None
        lines.append(
            MetricLine(
                metric=name,
                aggregate=getattr(total, name),
                row_mean=getattr(row_mean, name),
                difference=difference,
            )
        )
    return WeightedAggregate(
        total=total,
        totals=totals,
        rows=tuple(funnel_metrics(row) for row in row_ratios),
        row_mean=row_mean,
        row_mean_is_wrong=True,
        row_mean_note=ROW_MEAN_WRONG_NOTE,
        lines=tuple(lines),
    )


def aggregate_facts(facts: Iterable[AdFact]) -> WeightedAggregate:
    """聚合同币种、同活动、同归因窗口的多行事实（FR-058）。"""
    items = tuple(facts)
    if not items:
        raise InvalidMetricInput("输入非法：至少需要一行投放事实")
    for fact in items:
        validate_fact_metrics(fact)
    _validate_common_group(items)
    return _aggregate_validated(items)
