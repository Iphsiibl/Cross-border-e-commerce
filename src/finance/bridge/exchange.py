"""FR-044 历史汇率与币种处理。

- 原生 USD 成本直接使用，无须汇率来源或日期（Q-030）；
- CNY 成本按订单保存的“1 USD = rate CNY”相除：CNY ÷ rate = USD；
- 缺历史汇率、缺来源或日期、汇率无效、币种不明或暂不支持时停止，不给出 USD 成本；
- today_rate_config / future_rate_config 仅作为显式只读配置占位，历史复算一律不读取。
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

from finance.basis import AmountField, ExchangeRate
from finance.precision import fraction_decimal, money_result

from .model import (
    NATIVE_USD_NOTE,
    RATE_DIRECTION,
    CostConversion,
    ExchangeRateMetadata,
)

SUPPORTED_CURRENCIES = ("USD", "CNY")


def divide_exact(numerator: Decimal, denominator: Decimal) -> Decimal:
    """按比值的十进制精度要求相除（保留有限商，循环商误差不跨越半分界点）。"""
    return fraction_decimal(Fraction(numerator) / Fraction(denominator))


def _stopped(
    amount: Decimal | None,
    currency: str | None,
    reasons: tuple[str, ...],
    required: tuple[str, ...],
) -> CostConversion:
    return CostConversion(
        ok=False,
        usd_cost=None,
        usd_cost_display=None,
        usd_cost_cents=None,
        currency=None,
        original_amount=amount,
        original_currency=currency,
        native_usd=False,
        metadata=None,
        stop_reasons=reasons,
        required_items=required,
    )


def _rate_stop_problems(rate: ExchangeRate) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """把 ExchangeRate 的无效原因拆成停止原因与所需补充项。"""
    detail = rate.unusable_reason or "汇率无效"
    reasons: list[str] = []
    required: list[str] = []
    if "汇率来源缺失" in detail:
        reasons.append("汇率来源缺失：订单历史汇率必须带来源")
        required.append("汇率来源")
    if "汇率日期缺失" in detail:
        reasons.append("汇率日期缺失：订单历史汇率必须带日期")
        required.append("汇率日期")
    if "汇率日期无效" in detail:
        reasons.append("汇率日期无效：订单历史汇率日期须为 ISO 日期（YYYY-MM-DD）")
        required.append("有效汇率日期")
    if "汇率无效" in detail:
        reasons.append("汇率无效（须大于 0）：订单历史汇率必须为正数")
        required.append("有效的订单历史汇率（大于 0）")
    if not reasons:
        reasons.append(detail)
        required.append("订单历史汇率")
    return tuple(reasons), tuple(required)


def convert_cost(
    cost: AmountField | None,
    rate: ExchangeRate | None = None,
    *,
    today_rate_config: ExchangeRate | None = None,
    future_rate_config: ExchangeRate | None = None,
) -> CostConversion:
    """按 FR-044 把商品成本折为 USD，或返回停止原因与所需补充项。

    today_rate_config 与 future_rate_config 不参与历史复算：
    缺来源、日期或有效汇率时停止，不使用今日汇率，也不默认按 1 换算。
    """
    del today_rate_config, future_rate_config
    if cost is None or cost.amount is None:
        return _stopped(
            None,
            cost.currency if cost is not None else None,
            ("商品成本缺失：不按 0 计算",),
            ("商品成本",),
        )

    amount = cost.amount
    currency = cost.currency
    if currency is None or not currency.strip():
        return _stopped(
            amount,
            currency,
            ("币种不明：商品成本未提供币种，无法确定直接使用或换汇",),
            ("成本币种",),
        )

    if currency == "USD":
        result = money_result(amount)
        return CostConversion(
            ok=True,
            usd_cost=amount,
            usd_cost_display=result.display,
            usd_cost_cents=result.cents,
            currency="USD",
            original_amount=amount,
            original_currency="USD",
            native_usd=True,
            metadata=None,
        )

    if currency != "CNY":
        return _stopped(
            amount,
            currency,
            (f"币种 {currency} 暂不支持折算，仅支持 USD 或 CNY",),
            ("成本币种（USD 或 CNY）",),
        )

    if rate is None:
        return _stopped(
            amount,
            currency,
            ("缺历史汇率：未提供订单保存的汇率、汇率日期与来源，停止换算",),
            ("订单历史汇率", "汇率来源", "汇率日期"),
        )

    if not rate.usable:
        reasons, required = _rate_stop_problems(rate)
        return _stopped(amount, currency, reasons, required)

    usd_cost = divide_exact(amount, rate.value)
    result = money_result(usd_cost)
    metadata = ExchangeRateMetadata(
        rate=rate.value,
        source=rate.source or "",
        date=rate.as_of or "",
        direction=RATE_DIRECTION,
    )
    return CostConversion(
        ok=True,
        usd_cost=usd_cost,
        usd_cost_display=result.display,
        usd_cost_cents=result.cents,
        currency="USD",
        original_amount=amount,
        original_currency="CNY",
        native_usd=False,
        metadata=metadata,
    )


def native_usd_note() -> str:
    return NATIVE_USD_NOTE
