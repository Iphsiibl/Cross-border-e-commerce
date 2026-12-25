"""T-206 / FR-010 利润测算：复算佣金、FBA 配送费、仓储费、运费、关税、净利润与利润率。

依据 FR-010、Q-018、Q-020：
- 首版仅支持站点 US、币种 USD，其余在执行前拒绝（Q-020、Q-087）。
- 佣金费率默认 15%，最低 0.30 USD；15% 仅作明示估算并在结果中标注。
- FBA 配送费按调用方提供的费率表查表；条目须带站点、类目、尺寸档与生效期。
  缺适用费率表时不认定实际利润，只输出可算项并说明缺失，不把缺数据按 0 计。
- 售价或成本缺失时返回补充请求，不使用默认值；29.99 与 8.50 美元仅在
  用户明确选择示例测算（example=True）时代入，标明假设且 example_only=True，
  不据此触发真实调研淘汰或推荐（Q-018）。
- 售价为 0 时利润率字段为空并说明分母为 0（§9.7）。
- 关税按成本价 × 税率（小数比率，0.10 表示 10%）计算；仓储费为可选入参，
  未提供时按 0 计（FR-010 输入未列仓储费，待业务确认）。
- 只读纯函数，无共享可变状态，可安全并发调用。
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

from finance.precision import fraction_decimal, money_result
from research.config import ConfigError, validate_currency, validate_site

from ._values import is_missing, optional_text, parse_decimal, parse_non_negative
from .fees import FbaFeeEntry, FbaFeeTable, find_fee_entry, parse_iso_date
from .models import (
    COMMISSION_ESTIMATE_NOTE,
    COMMISSION_RATE,
    DEFAULT_MARGIN_CURRENCY,
    DEFAULT_MARGIN_SITE,
    EXAMPLE_COST,
    EXAMPLE_NOTE,
    EXAMPLE_PRICE,
    MINIMUM_COMMISSION,
    SIZE_TIERS,
    InvalidMarginInput,
    MarginEstimate,
    MarginStatus,
)


def _normalize_site_currency(site: object, currency: object) -> tuple[str, str]:
    if site is None:
        site = DEFAULT_MARGIN_SITE
    if currency is None:
        currency = DEFAULT_MARGIN_CURRENCY
    try:
        normalized_site = validate_site(site)
        normalized_currency = validate_currency(currency)
    except ConfigError as exc:
        raise InvalidMarginInput(str(exc)) from exc
    return normalized_site, normalized_currency


def _parse_commission_params(
    commission_rate: object, minimum_commission: object
) -> tuple[Decimal, Decimal]:
    if commission_rate is None:
        rate = COMMISSION_RATE
    else:
        rate = parse_decimal(commission_rate, "佣金费率")
    if rate < 0 or rate > 1:
        raise InvalidMarginInput("佣金费率无效：须在 0～1 之间")
    if minimum_commission is None:
        minimum = MINIMUM_COMMISSION
    else:
        minimum = parse_non_negative(minimum_commission, "最低佣金")
    return rate, minimum


def _missing_input_result(
    *,
    site: str,
    currency: str,
    price: Decimal | None,
    cost: Decimal | None,
    rate: Decimal,
    minimum: Decimal,
) -> MarginEstimate:
    labels: list[str] = []
    reasons: list[str] = []
    if price is None:
        labels.append("售价")
        reasons.append("缺少售价，请补充（不使用默认值 29.99）")
    if cost is None:
        labels.append("成本")
        reasons.append("缺少成本，请补充（不使用默认值 8.50）")
    supplement = (
        f"请补充：{'、'.join(labels)}；"
        "本模块不使用默认售价或成本，如需示例测算请明确选择示例测算"
    )
    return MarginEstimate(
        status=MarginStatus.NEEDS_INPUT,
        site=site,
        currency=currency,
        price=price,
        cost=cost,
        commission_rate=rate,
        minimum_commission=minimum,
        commission=None,
        fba_fee=None,
        storage_fee=None,
        shipping_fee=None,
        tariff=None,
        total_fees=None,
        net_profit=None,
        profit_margin_percent=None,
        profit_margin_reason=None,
        missing_fields=tuple(labels),
        missing_reasons=tuple(reasons),
        supplement_request=supplement,
        annotations=(),
        example_only=False,
    )


def estimate_margin(
    *,
    price: object = None,
    cost: object = None,
    size_tier: object = None,
    category: object = None,
    site: object = None,
    currency: object = None,
    shipping_fee: object = None,
    tax_rate: object = None,
    storage_fee: object = None,
    commission_rate: object = None,
    minimum_commission: object = None,
    weight: object = None,
    dimensions: object = None,
    effective_on: object = None,
    fee_table: FbaFeeTable | None = None,
    example: object = False,
) -> MarginEstimate:
    """按 FR-010 测算选品利润；只读无副作用。"""
    if not isinstance(example, bool):
        raise InvalidMarginInput("示例测算标记无效：example 须为布尔值")

    normalized_site, normalized_currency = _normalize_site_currency(site, currency)
    rate, minimum = _parse_commission_params(commission_rate, minimum_commission)

    price_missing = is_missing(price)
    cost_missing = is_missing(cost)
    parsed_price = None if price_missing else parse_non_negative(price, "售价")
    parsed_cost = None if cost_missing else parse_non_negative(cost, "成本")

    if (price_missing or cost_missing) and not example:
        return _missing_input_result(
            site=normalized_site,
            currency=normalized_currency,
            price=parsed_price,
            cost=parsed_cost,
            rate=rate,
            minimum=minimum,
        )

    if example:
        if parsed_price is None:
            parsed_price = EXAMPLE_PRICE
        if parsed_cost is None:
            parsed_cost = EXAMPLE_COST

    parsed_size_tier = optional_text(size_tier, "尺寸档")
    parsed_category = optional_text(category, "类目")
    parsed_weight = None if weight is None else parse_non_negative(weight, "重量")
    parsed_dimensions = optional_text(dimensions, "尺寸")
    parsed_shipping = (
        None if is_missing(shipping_fee) else parse_non_negative(shipping_fee, "运费")
    )
    parsed_tax = None if is_missing(tax_rate) else parse_non_negative(tax_rate, "税率")
    parsed_storage = (
        Decimal("0")
        if storage_fee is None
        else parse_non_negative(storage_fee, "仓储费")
    )

    if fee_table is not None and not isinstance(fee_table, FbaFeeTable):
        raise InvalidMarginInput("费率表无效：须为 FbaFeeTable")

    missing_fields: list[str] = []
    missing_reasons: list[str] = []
    fee_entry: FbaFeeEntry | None = None
    parsed_effective_on: str | None = None

    if fee_table is None:
        missing_fields.append("FBA 配送费")
        missing_reasons.append("缺少适用 FBA 费率：未提供费率表，不认定实际利润")
    elif parsed_category is None:
        missing_fields.append("FBA 配送费")
        missing_reasons.append(
            "缺少适用 FBA 费率：缺少类目，无法匹配费率表，不认定实际利润"
        )
    elif parsed_size_tier is None:
        missing_fields.append("FBA 配送费")
        missing_reasons.append(
            "缺少适用 FBA 费率：缺少尺寸档，无法匹配费率表，不认定实际利润"
        )
    else:
        if is_missing(effective_on):
            raise InvalidMarginInput(
                "生效日无效：查 FBA 费率表须提供有效日期 effective_on（YYYY-MM-DD）"
            )
        parsed_effective_on = parse_iso_date(effective_on, "生效日")
        fee_entry = find_fee_entry(
            fee_table,
            site=normalized_site,
            category=parsed_category,
            size_tier=parsed_size_tier,
            effective_on=parsed_effective_on,
        )
        if fee_entry is None:
            missing_fields.append("FBA 配送费")
            if parsed_size_tier not in SIZE_TIERS:
                missing_reasons.append(
                    f"缺少适用 FBA 费率：尺寸档「{parsed_size_tier}」不在费率表"
                    f"（{' / '.join(SIZE_TIERS)}）中，不认定实际利润"
                )
            else:
                missing_reasons.append(
                    f"缺少适用 FBA 费率：站点 {normalized_site}、类目 {parsed_category}、"
                    f"尺寸档 {parsed_size_tier} 在 {parsed_effective_on} "
                    "无适用费率表条目，不认定实际利润"
                )

    if parsed_shipping is None:
        missing_fields.append("运费")
        missing_reasons.append("缺少运费：不认定实际利润（缺数据不按 0 计）")
    if parsed_tax is None:
        missing_fields.append("税率")
        missing_reasons.append("缺少税率：不认定实际利润（缺数据不按 0 计）")

    price_fraction = Fraction(parsed_price)
    cost_fraction = Fraction(parsed_cost)
    commission_fraction = max(
        price_fraction * Fraction(rate), Fraction(minimum)
    )
    commission = fraction_decimal(commission_fraction)

    annotations: list[str] = []
    if example:
        annotations.append(EXAMPLE_NOTE)
        annotations.append(
            "示例测算假设：售价 "
            f"{money_result(parsed_price).display} {normalized_currency}、成本 "
            f"{money_result(parsed_cost).display} {normalized_currency}"
        )
    if Fraction(rate) == Fraction(15, 100):
        annotations.append(COMMISSION_ESTIMATE_NOTE)
    if storage_fee is None:
        annotations.append("仓储费未提供，假设为 0，仅供测算")

    fee_table_version = fee_table.version if fee_table is not None else None
    fee_table_source = fee_table.source if fee_table is not None else None
    tariff = (
        None
        if parsed_tax is None
        else fraction_decimal(cost_fraction * Fraction(parsed_tax))
    )

    if missing_fields:
        return MarginEstimate(
            status=MarginStatus.INCOMPLETE,
            site=normalized_site,
            currency=normalized_currency,
            price=parsed_price,
            cost=parsed_cost,
            commission_rate=rate,
            minimum_commission=minimum,
            commission=commission,
            fba_fee=None if fee_entry is None else fee_entry.fulfillment_fee,
            storage_fee=parsed_storage,
            shipping_fee=parsed_shipping,
            tariff=tariff,
            total_fees=None,
            net_profit=None,
            profit_margin_percent=None,
            profit_margin_reason=None,
            missing_fields=tuple(missing_fields),
            missing_reasons=tuple(missing_reasons),
            supplement_request=None,
            annotations=tuple(annotations),
            example_only=example,
            size_tier=parsed_size_tier,
            category=parsed_category,
            effective_on=parsed_effective_on,
            fee_table_version=fee_table_version,
            fee_table_source=fee_table_source,
            fee_effective_from=(
                None if fee_entry is None else fee_entry.effective_from
            ),
            fee_effective_to=None if fee_entry is None else fee_entry.effective_to,
            weight=parsed_weight,
            dimensions=parsed_dimensions,
        )

    storage_fraction = Fraction(parsed_storage)
    shipping_fraction = Fraction(parsed_shipping)
    tariff_fraction = cost_fraction * Fraction(parsed_tax)
    total_fraction = (
        commission_fraction
        + Fraction(fee_entry.fulfillment_fee)
        + storage_fraction
        + shipping_fraction
        + tariff_fraction
    )
    net_fraction = price_fraction - cost_fraction - total_fraction

    if parsed_price == 0:
        margin = None
        margin_reason = "售价为 0，利润率分母为 0，不输出利润率"
    else:
        margin = fraction_decimal(net_fraction / price_fraction * 100)
        margin_reason = None

    return MarginEstimate(
        status=MarginStatus.COMPLETE,
        site=normalized_site,
        currency=normalized_currency,
        price=parsed_price,
        cost=parsed_cost,
        commission_rate=rate,
        minimum_commission=minimum,
        commission=commission,
        fba_fee=fee_entry.fulfillment_fee,
        storage_fee=parsed_storage,
        shipping_fee=parsed_shipping,
        tariff=tariff,
        total_fees=fraction_decimal(total_fraction),
        net_profit=fraction_decimal(net_fraction),
        profit_margin_percent=margin,
        profit_margin_reason=margin_reason,
        missing_fields=(),
        missing_reasons=(),
        supplement_request=None,
        annotations=tuple(annotations),
        example_only=example,
        size_tier=parsed_size_tier,
        category=parsed_category,
        effective_on=parsed_effective_on,
        fee_table_version=fee_table_version,
        fee_table_source=fee_table_source,
        fee_effective_from=fee_entry.effective_from,
        fee_effective_to=fee_entry.effective_to,
        weight=parsed_weight,
        dimensions=parsed_dimensions,
    )


__all__ = ["estimate_margin"]
