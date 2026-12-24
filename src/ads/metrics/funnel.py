"""流量漏斗指标（FR-057 / ACC-033、ACC-042、ACC-401）。

CTR = 点击 ÷ 曝光；CVR = 归因订单 ÷ 点击；CPC = 花费 ÷ 点击；
ACOS = 花费 ÷ 归因销售；ROAS = 归因销售 ÷ 花费。
分母为 0 返回 None；负输入拒绝计算并说明；比率计算复用 T-101 公开接口。
"""

from __future__ import annotations

from fractions import Fraction

from finance.precision import fraction_decimal

from .models import (
    RECIPROCAL_NOTE,
    FunnelMetrics,
    InvalidMetricInput,
)


def _non_negative_int(label: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidMetricInput(f"输入非法：{label}须为非负整数")
    if value < 0:
        raise InvalidMetricInput(f"输入非法：{label}不能为负数")
    return value


def validate_inputs(
    impressions: object,
    clicks: object,
    attributed_orders: object,
    spend_cents: object,
    attributed_sales_cents: object,
) -> tuple[int, int, int, int, int]:
    """校验输入，保留计数和原始分币。"""
    return (
        _non_negative_int("曝光", impressions),
        _non_negative_int("点击", clicks),
        _non_negative_int("归因订单", attributed_orders),
        _non_negative_int("花费分币", spend_cents),
        _non_negative_int("归因销售分币", attributed_sales_cents),
    )


def _ratio(numerator: int, denominator: int) -> Fraction | None:
    return Fraction(numerator, denominator) if denominator else None


def funnel_ratios(
    impressions: int, clicks: int, orders: int, spend_cents: int, sales_cents: int
) -> dict[str, Fraction | None]:
    """从已校验的计数和分币构造精确比率。"""
    return {
        "ctr": _ratio(clicks, impressions),
        "cpc": _ratio(spend_cents, clicks * 100),
        "cvr": _ratio(orders, clicks),
        "acos": _ratio(spend_cents, sales_cents),
        "roas": _ratio(sales_cents, spend_cents) if sales_cents else None,
    }


def funnel_metrics(
    ratios: dict[str, Fraction | None], *, announce_reciprocal: bool = True
) -> FunnelMetrics:
    values = {
        name: None if value is None else fraction_decimal(value)
        for name, value in ratios.items()
    }
    reciprocal = announce_reciprocal and ratios["roas"] is not None
    return FunnelMetrics(
        **values,
        null_flag=any(value is None for value in ratios.values()),
        reciprocal_note=RECIPROCAL_NOTE if reciprocal else None,
    )


def compute_funnel(
    impressions: int,
    clicks: int,
    attributed_orders: int,
    spend_cents: int,
    attributed_sales_cents: int,
) -> FunnelMetrics:
    """按 FR-057 计算单个合计口径的 CTR、CPC、CVR、ACOS、ROAS。"""
    inputs = validate_inputs(
        impressions, clicks, attributed_orders, spend_cents, attributed_sales_cents
    )
    return funnel_metrics(funnel_ratios(*inputs))
