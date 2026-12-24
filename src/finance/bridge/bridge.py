"""FR-043 单笔利润桥计算。

净销售 = 标价销售 − 折扣 − 退款；
贡献利润 = 净销售 − 商品成本 − 平台费 − 履约费 − 广告费；
贡献率 = 贡献利润 ÷ 净销售；净销售不大于 0 或关键成本缺失时贡献率为 null 并说明。
只读纯计算，无共享可变状态，同一输入重复或并发计算一致（Q-035）。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import Any, Iterable, Sequence, cast

from finance.basis import (
    AmountField,
    BasisReport,
    ExchangeRate,
    FieldDefinition,
    build_basis_report,
)
from finance.precision import (
    MoneyFormatError,
    display_percent,
    fraction_decimal,
    money_result,
    ratio_json,
    sum_amounts,
)

from .exchange import convert_cost
from .model import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW_COST,
    CONFIDENCE_STOPPED,
    CostConversion,
    SCOPE_NOTE,
    BridgeItem,
    BridgeResult,
    ErpComparison,
    ErpDifferenceComponent,
    RateImpact,
)

BRIDGE_ORDER = ("标价销售", "折扣", "退款", "商品成本", "平台费", "履约费", "广告费")
REQUIRED_SALES = ("标价销售", "折扣", "退款")
OTHER_COST_FIELDS = ("平台费", "履约费", "广告费")
ORDER_AMOUNT_FIELDS = (*REQUIRED_SALES, *OTHER_COST_FIELDS, "已收款")


def _unique(items: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def _index_amounts(amounts: Sequence[AmountField]) -> dict[str, AmountField]:
    by_name: dict[str, AmountField] = {}
    duplicates: set[str] = set()
    for field in amounts:
        if not isinstance(field, AmountField):
            raise TypeError("amounts 只接受 finance.basis.AmountField")
        if field.name in by_name:
            duplicates.add(field.name)
        by_name[field.name] = field
    if duplicates:
        raise ValueError(f"金额字段名称重复：{'、'.join(sorted(duplicates))}")
    return by_name


def _amount_of(by_name: dict[str, AmountField], name: str) -> Decimal | None:
    field = by_name.get(name)
    return field.amount if field is not None else None


def _required_amount(by_name: dict[str, AmountField], name: str) -> Decimal:
    value = _amount_of(by_name, name)
    if value is None:
        raise ValueError(f"缺少金额 {name}")
    return value


def _money_pair(value: Decimal | None) -> tuple[str | None, int | None]:
    if value is None:
        return None, None
    result = money_result(value)
    return result.display, result.cents


def _bridge_items(
    by_name: dict[str, AmountField], usd_cost: Decimal | None
) -> tuple[BridgeItem, ...]:
    items: list[BridgeItem] = []
    for name in BRIDGE_ORDER:
        field = by_name.get(name)
        amount = usd_cost if name == "商品成本" else (
            field.amount if field is not None and field.currency == "USD" else None
        )
        display, cents = _money_pair(amount)
        items.append(
            BridgeItem(
                name=name,
                kind="base" if name == "标价销售" else "deduction",
                amount=amount,
                display=display,
                cents=cents,
            )
        )
    return tuple(items)


def _component(name: str, amount: Decimal) -> ErpDifferenceComponent:
    result = money_result(amount)
    return ErpDifferenceComponent(
        name=name, amount=amount, display=result.display, cents=result.cents
    )


def _rate_impact(
    *,
    conversion: CostConversion,
    baseline_rate: Decimal | None,
    exact_cost: Fraction,
) -> RateImpact | None:
    """相对基准汇率重算 USD 成本与贡献利润的差额（ACC-307）。

    基准汇率只在调用方显式提供时参与展示对比，不给默认值。
    """
    if baseline_rate is None or conversion.metadata is None:
        return None
    assert conversion.original_amount is not None
    assert conversion.usd_cost is not None and conversion.usd_cost_display is not None
    baseline_cost = Fraction(conversion.original_amount) / Fraction(baseline_rate)
    baseline = money_result(fraction_decimal(baseline_cost))
    # 其余金额不变，当前成本增量即贡献利润减量。
    difference = money_result(fraction_decimal(exact_cost - baseline_cost))
    return RateImpact(
        baseline_rate=baseline_rate,
        current_rate=conversion.metadata.rate,
        baseline_usd_cost=baseline.exact,
        baseline_usd_cost_display=baseline.display,
        current_usd_cost=conversion.usd_cost,
        current_usd_cost_display=conversion.usd_cost_display,
        cost_difference=difference.exact,
        cost_difference_display=difference.display,
        profit_difference=difference.exact,
        profit_difference_display=difference.display,
        label="汇率变动影响",
    )


def _erp_comparison(
    *,
    by_name: dict[str, AmountField],
    price: Decimal,
    discount: Decimal,
    refund: Decimal,
    platform: Decimal,
    exact_cost: Fraction,
    profit: Decimal,
    exact_profit: Fraction,
) -> ErpComparison | None:
    """已收款提供时输出本地 ERP 口径并排对照（ACC-305、Q-036）。

    ERP 口径 = 已收款 − 退款 − 平台费 − 商品成本（USD）。只有当已收款等于
    标价销售 − 折扣时，差额才等于履约费 + 广告费，且仅在该假设下成立。
    """
    received = _amount_of(by_name, "已收款")
    if received is None:
        return None
    fulfillment = _required_amount(by_name, "履约费")
    ad = _required_amount(by_name, "广告费")

    erp_exact = Fraction(received) - Fraction(refund) - Fraction(platform) - exact_cost
    erp_profit = fraction_decimal(erp_exact)
    difference = fraction_decimal(erp_exact - exact_profit)
    components = (
        _component("履约费", fulfillment),
        _component("广告费", ad),
    )
    discounted = sum_amounts([price, discount.copy_negate()])
    comparable = received == discounted

    agent_result = money_result(profit)
    erp_result = money_result(erp_profit)
    difference_result = money_result(difference)
    received_display = money_result(received).display
    price_display = money_result(price).display
    discount_display = money_result(discount).display
    discounted_display = money_result(discounted).display

    if comparable:
        note = (
            f"差额 {difference_result.display} 等于履约费 {components[0].display} "
            f"加广告费 {components[1].display}；仅在该假设下成立："
            f"已收款 {received_display} = 标价销售 {price_display} − 折扣 {discount_display}，"
            "且 ERP 口径未扣履约费与广告费。"
        )
    else:
        note = (
            f"已收款 {received_display} 与标价销售 − 折扣 {discounted_display} 不一致，"
            f"并排差额 {difference_result.display} 包含已收款与折后金额差异，"
            f"不可仅归因于履约费 {components[0].display} 与广告费 {components[1].display}，待核对。"
        )

    return ErpComparison(
        agent_contribution_profit=profit,
        agent_contribution_profit_display=agent_result.display,
        erp_contribution_profit=erp_profit,
        erp_contribution_profit_display=erp_result.display,
        difference=difference,
        difference_display=difference_result.display,
        components=components,
        assumption_note=note,
        comparable=comparable,
    )


def calculate_profit_bridge(
    amounts: Sequence[AmountField],
    rate: ExchangeRate | None = None,
    *,
    baseline_rate: int | str | Decimal | None = None,
    as_of: str | None = None,
    order_currency: str | None = None,
    definitions: Sequence[FieldDefinition] = (),
    today_rate_config: ExchangeRate | None = None,
    future_rate_config: ExchangeRate | None = None,
) -> BridgeResult:
    """按 FR-043/FR-044 计算单笔利润桥。只读、无共享可变状态。

    today_rate_config 与 future_rate_config 只接受显式传入但不参与历史复算；
    历史订单只使用 rate 保存的汇率，缺来源、日期或有效汇率时停止。
    """
    try:
        if not isinstance(as_of, str) or date.fromisoformat(as_of).isoformat() != as_of:
            raise ValueError
    except ValueError:
        raise ValueError("as_of 必须是有效的 YYYY-MM-DD 业务日期") from None
    if order_currency == "USD":
        amounts = [
            replace(item, currency="USD")
            if item.name in ORDER_AMOUNT_FIELDS and not item.currency else item
            for item in amounts
        ]
    by_name = _index_amounts(amounts)
    baseline_value = ExchangeRate(baseline_rate).value if baseline_rate is not None else None
    if baseline_value is not None and baseline_value <= 0:
        raise ValueError("基准汇率须大于 0")
    # 四类口径支持更广的换汇范围。利润桥只向扣费表传入本场景允许计值的金额。
    basis_amounts = [
        replace(field, value=None)
        if field.name in ORDER_AMOUNT_FIELDS and field.currency != "USD"
        else field
        for field in amounts
    ]
    basis_report: BasisReport = build_basis_report(basis_amounts, list(definitions), rate)
    conversion = convert_cost(
        by_name.get("商品成本"),
        rate,
        today_rate_config=today_rate_config,
        future_rate_config=future_rate_config,
    )

    def assemble(
        *,
        status: str,
        confidence: str,
        net_sales: Decimal | None = None,
        profit: Decimal | None = None,
        rate_exact: Decimal | None = None,
        rate_json_value: dict[str, Any] | None = None,
        erp: ErpComparison | None = None,
        impact: RateImpact | None = None,
        notes: Iterable[str] = (),
        stop_reasons: Iterable[str] = (),
        required: Iterable[str] = (),
        cost_usd: Decimal | None = None,
    ) -> BridgeResult:
        ns_display, ns_cents = _money_pair(net_sales)
        profit_display, profit_cents = _money_pair(profit)
        return BridgeResult(
            status=status,
            net_sales=net_sales,
            net_sales_display=ns_display,
            net_sales_cents=ns_cents,
            contribution_profit=profit,
            contribution_profit_display=profit_display,
            contribution_profit_cents=profit_cents,
            contribution_rate=display_percent(rate_exact) if rate_exact is not None else None,
            contribution_rate_exact=rate_exact,
            contribution_rate_json=rate_json_value,
            bridge_items=_bridge_items(by_name, cost_usd),
            cost_conversion=conversion,
            erp_comparison=erp,
            rate_impact=impact,
            scope_note=SCOPE_NOTE,
            confidence=confidence,
            notes=_unique(notes),
            stop_reasons=_unique(stop_reasons),
            required_items=_unique(required),
            as_of=as_of,
            basis_report=basis_report,
        )

    # 收集订单币种和缺项问题，避免早退后需要重复补录。
    currency_reasons = []
    if order_currency not in (None, "USD"):
        currency_reasons.append("仅支持 USD 订单金额")
    for name in ORDER_AMOUNT_FIELDS:
        field = by_name.get(name)
        if field is not None and field.amount is not None and field.currency != "USD":
            currency_reasons.append(
                f"{name} 币种 {field.currency or '不明'} 非 USD：利润桥仅支持 USD 订单金额，未换算即停止",
            )

    missing_sales = [name for name in REQUIRED_SALES if _amount_of(by_name, name) is None]
    missing_costs = [
        name for name in ("商品成本", *OTHER_COST_FIELDS) if _amount_of(by_name, name) is None
    ]
    cost_notes = ()
    if missing_costs:
        joined = "、".join(missing_costs)
        cost_notes = (f"关键成本缺失：{joined} 金额缺失，贡献利润与贡献率不认定（不按 0 计算）",)

    if currency_reasons or missing_sales:
        sales_reasons = [
            f"缺少输入：{name} 金额缺失，停止计算，不按 0 处理" for name in missing_sales
        ]
        exchange_reasons = conversion.stop_reasons if "商品成本" not in missing_costs else ()
        reasons = (*currency_reasons, *sales_reasons, *cost_notes, *exchange_reasons)
        required = ["USD 订单金额"] if currency_reasons else []
        return assemble(
            status="stopped",
            confidence=CONFIDENCE_STOPPED,
            notes=reasons,
            stop_reasons=reasons,
            required=(*required, *missing_sales, *missing_costs, *conversion.required_items),
        )

    price = _required_amount(by_name, "标价销售")
    discount = _required_amount(by_name, "折扣")
    refund = _required_amount(by_name, "退款")
    net_sales = sum_amounts([price, discount.copy_negate(), refund.copy_negate()])

    if not conversion.ok and "商品成本" not in missing_costs:
        reasons = (*conversion.stop_reasons, *cost_notes)
        return assemble(
            status="stopped",
            net_sales=net_sales,
            confidence=CONFIDENCE_STOPPED,
            notes=reasons,
            stop_reasons=reasons,
            required=(*conversion.required_items, *missing_costs),
        )

    if missing_costs:
        return assemble(
            status="incomplete",
            net_sales=net_sales,
            confidence=CONFIDENCE_LOW_COST,
            notes=cost_notes,
            required=tuple(missing_costs),
        )

    platform = _required_amount(by_name, "平台费")
    fulfillment = _required_amount(by_name, "履约费")
    ad = _required_amount(by_name, "广告费")
    usd_cost = cast(Decimal, conversion.usd_cost)
    exact_cost = (
        Fraction(_required_amount(by_name, "商品成本")) / Fraction(conversion.metadata.rate)
        if conversion.metadata is not None else Fraction(usd_cost)
    )
    exact_profit = Fraction(net_sales) - exact_cost - Fraction(platform) - Fraction(fulfillment) - Fraction(ad)
    profit = fraction_decimal(exact_profit)

    notes: list[str] = []
    rate_exact: Decimal | None = None
    rate_json_value: dict[str, Any] | None = None
    if net_sales <= 0:
        notes.append("净销售不大于 0，贡献率不输出正常利润率（返回 null）")
    else:
        rate_exact = fraction_decimal(exact_profit * 100 / Fraction(net_sales))
        try:
            rate_json_value = ratio_json(rate_exact)
        except MoneyFormatError:
            notes.append("贡献率超出 JSON 数值展示范围，百分数字符串仅展示，不用于记账")

    impact = _rate_impact(
        conversion=conversion,
        baseline_rate=baseline_value,
        exact_cost=exact_cost,
    )
    erp = _erp_comparison(
        by_name=by_name,
        price=price,
        discount=discount,
        refund=refund,
        platform=platform,
        exact_cost=exact_cost,
        profit=profit,
        exact_profit=exact_profit,
    )

    return assemble(
        status="computed",
        confidence=CONFIDENCE_HIGH,
        net_sales=net_sales,
        profit=profit,
        rate_exact=rate_exact,
        rate_json_value=rate_json_value,
        erp=erp,
        impact=impact,
        notes=notes,
        cost_usd=usd_cost,
    )
