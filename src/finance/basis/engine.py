"""四类口径的分类与计算引擎。

只读、无共享可变状态：同一输入重复或并发计算结果一致（Q-035）。
未知项与缺失金额不按 0 处理（FR-042、C-04、§9.3.6）。
金额加减按实际位数精确计算，换汇除法使用局部十进制上下文，调用方的全局精度不影响结果。
"""

from collections import Counter
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from typing import Iterable, Sequence

from .._amount import exact_sum
from .definitions import (
    AGENT_COST_FIELDS,
    AGENT_FORMULA_FIELDS,
    ERP_COST_FIELDS,
    ERP_FORMULA_FIELDS,
    FAMILY_AGENT,
    FAMILY_ERP,
    REPORT_CURRENCY_DEFAULT,
    SCOPE_CONTRIBUTION,
    SCOPE_META,
    SCOPE_NET_RECEIVED,
    SCOPE_ORDER_AMOUNT,
    SCOPE_SETTLEMENT,
    SETTLEMENT_FIELDS,
)
from .model import (
    CALC_PRECISION,
    AmountField,
    BasisReport,
    DeductionItem,
    DeductionStatus,
    DeductionTable,
    ExchangeRate,
    FieldDefinition,
    ScopeResult,
    fmt,
    fmt_rate,
)

_RECEIPT_FIELDS = ("收款", "已收款")
_DERIVATION_FIELDS = ("标价销售", "折扣", "收款", "已收款")
_ALL_FORMULA = frozenset(AGENT_FORMULA_FIELDS) | frozenset(ERP_FORMULA_FIELDS)
_AGENT_META = SCOPE_META[(SCOPE_CONTRIBUTION, FAMILY_AGENT)]
_ERP_META = SCOPE_META[(SCOPE_CONTRIBUTION, FAMILY_ERP)]
_NET_META = SCOPE_META[(SCOPE_NET_RECEIVED, None)]
# ERP 公式不含、但 Agent 公式含有的费用，须在 ERP 扣费范围表中标注（Q-036）
_AGENT_ONLY_FEES = tuple(f for f in AGENT_FORMULA_FIELDS if f not in ERP_FORMULA_FIELDS)
_SETTLEMENT_PENDING = "结算：未提供结算金额字段（结算金额、平台应付、平台实付），待补"
# 字段定义存在但未声明是否计入时的说明；确无定义时用另一句
_DEFINITION_UNSET = "字段定义未说明是否计入"
_DEFINITION_MISSING = "未提供口径定义"


def _unique(items: Iterable[str]) -> tuple[str, ...]:
    """去重保序。"""
    return tuple(dict.fromkeys(items))


def _value_of(
    field: AmountField | None,
    rate: ExchangeRate | None,
    report_currency: str,
) -> tuple[Decimal | None, str | None, str]:
    """把一个金额字段折算到报告币种。

    返回 (金额或 None, 换算说明或 None, 未计入原因)。金额无法计值时原因非空；
    无问题时原因为空串。折算方向固定：1 USD = rate CNY，CNY ÷ rate = USD（FR-044）。
    """
    if field is None:
        return None, None, "金额未提供"
    amount = field.amount
    if amount is None:
        return None, None, "金额未提供"
    if field.currency is None:
        return None, None, "币种不明"
    if field.currency == report_currency:
        return amount, None, ""
    if field.currency == "CNY":
        if rate is None or not rate.usable:
            detail = rate.unusable_reason if rate is not None else "未提供汇率"
            return None, None, f"缺有效汇率（{detail}）"
        converted = _convert(amount, rate.value)
        note = (
            f"由 {fmt(amount)} CNY 按汇率 {fmt_rate(rate.value)} 折算，"
            f"来源：{rate.source}，日期：{rate.as_of}"
        )
        return converted, note, ""
    return None, None, f"币种 {field.currency} 暂不支持折算"


def _unvalued_note(amount: Decimal, currency: str | None, reason: str) -> str:
    """无法计值时的说明：保留原金额、币种与具体原因，且不按 0 处理。"""
    if currency:
        head = f"金额 {fmt(amount)} {currency}"
    else:
        head = f"金额 {fmt(amount)}"
    return f"{head}，{reason}，未计入且不按 0 处理，待补"


def _formula_item(
    name: str,
    field: AmountField | None,
    rate: ExchangeRate | None,
    report_currency: str,
) -> DeductionItem:
    """既知公式项：有金额且可计值标已扣；金额缺失或无法计值标未知并列入待补。

    金额无法计值（缺有效汇率、币种不明、币种不支持）时不得标「已扣」：
    已扣意味着金额确定，缺依据时只能标未知并说明原因（FR-042、C-04）。
    """
    if field is None:
        return DeductionItem(
            name, DeductionStatus.UNKNOWN, None, None, None, "金额未提供，待补"
        )
    raw = field.amount
    if raw is None:
        return DeductionItem(
            name, DeductionStatus.UNKNOWN, None, None, None, "金额未提供，待补"
        )
    amount, note, reason = _value_of(field, rate, report_currency)
    if amount is None:
        return DeductionItem(
            name,
            DeductionStatus.UNKNOWN,
            None,
            field.currency,
            field.source,
            _unvalued_note(raw, field.currency, reason),
        )
    return DeductionItem(
        name, DeductionStatus.DEDUCTED, amount, report_currency, field.source, note
    )


def _extra_item(
    name: str,
    field: AmountField | None,
    definition: FieldDefinition | None,
    closed_world: bool,
    family: str,
) -> DeductionItem:
    """公式外的费用：字段定义明确不计入标未扣；开放口径标未知，封闭口径标未扣。"""
    amount = field.amount if field is not None else None
    currency = field.currency if field is not None else None
    source = field.source if field is not None else None
    if definition is not None and SCOPE_CONTRIBUTION in definition.excluded_from:
        return DeductionItem(
            name, DeductionStatus.NOT_DEDUCTED, amount, currency, source, "字段定义明确不计入"
        )
    if closed_world:
        return DeductionItem(
            name, DeductionStatus.NOT_DEDUCTED, amount, currency, source, f"{family}定义不含此项"
        )
    detail = _DEFINITION_MISSING if definition is None else _DEFINITION_UNSET
    return DeductionItem(
        name,
        DeductionStatus.UNKNOWN,
        amount,
        currency,
        source,
        f"{detail}，未计入且不按 0 处理，待补",
    )


def _evidence(fields: Iterable[AmountField | None]) -> tuple[str, ...]:
    """按字段顺序收集证据来源，缺失标待补，去重保序。"""
    sources = []
    for field in fields:
        if field is not None and field.source:
            sources.append(field.source)
        else:
            sources.append("来源未提供（待补）")
    return _unique(sources)


def _rate_used(fields: Iterable[AmountField | None], report_currency: str) -> bool:
    """该口径是否真的用过汇率折算（CNY 金额折为报告币种）。"""
    return any(
        field is not None
        and field.amount is not None
        and field.currency == "CNY"
        and field.currency != report_currency
        for field in fields
    )


def _rate_source(
    rate: ExchangeRate | None,
    fields: Iterable[AmountField | None],
    report_currency: str,
) -> str | None:
    """该口径若真的用汇率折算过，返回汇率来源；否则返回 None。"""
    if rate is None or not rate.usable:
        return None
    source = rate.source
    if not source:
        return None
    if not _rate_used(fields, report_currency):
        return None
    return source


def _evidence_with_rate(
    fields: Sequence[AmountField | None],
    rate: ExchangeRate | None,
    report_currency: str,
) -> tuple[str, ...]:
    """口径的证据来源：字段来源 + 该口径实际用到的汇率来源（去重保序）。

    fields 只放真正参与该口径计算的字段：没参与取数的字段不进证据，
    也不因此出现「来源未提供（待补）」。
    """
    evidence = _evidence(fields)
    source = _rate_source(rate, fields, report_currency)
    if source is None:
        return evidence
    return _unique(evidence + (source,))


def _convert(numerator: Decimal, divisor: Decimal) -> Decimal:
    """仅在返回结果时相除。保留有限商，循环商的误差不跨越半分界点。"""
    n, d = numerator.as_tuple(), divisor.as_tuple()
    # d 位系数的 2、5 因子个数分别小于 4d；另留指数展开和分币比较所需位数。
    with localcontext() as ctx:
        ctx.prec = max(CALC_PRECISION, len(n.digits) + 4 * len(d.digits)
                       + max(0, n.exponent - d.exponent) + 4)
        return numerator / divisor


def _balance(
    fields: Sequence[AmountField | None], rate: ExchangeRate | None, report_currency: str
) -> Decimal | None:
    """首项减其余项。用原币金额合并同一订单的分子，不累加单行换汇近似值。"""
    native, cny = [], []
    for index, field in enumerate(fields):
        if field is None or field.amount is None or field.currency is None:
            return None
        signed = field.amount if index == 0 else field.amount.copy_negate()
        if field.currency == report_currency:
            native.append(signed)
        elif field.currency == "CNY":
            cny.append(signed)
        else:
            return None
    base = exact_sum(native)
    if not cny:
        return base
    if rate is None or not rate.usable:
        return None
    divisor = rate.value
    with localcontext() as ctx:
        ctx.prec = len(base.as_tuple().digits) + len(divisor.as_tuple().digits)
        numerator = exact_sum([base * divisor, *cny])
    return _convert(numerator, divisor)


def _resolve_receipt(
    by_name: dict[str, AmountField],
    rate: ExchangeRate | None,
    report_currency: str,
) -> tuple[list[str], list[str], bool]:
    """解析收款基数：优先直接提供的收款/已收款，否则按标价销售 − 折扣推算。

    返回参与字段名、原因列表和是否由标价与折扣推算。
    """
    for name in _RECEIPT_FIELDS:
        field = by_name.get(name)
        if field is None:
            continue
        amount, _, reason = _value_of(field, rate, report_currency)
        reasons = []
        if amount is None:
            reasons.append(f"{name} {reason}，未计入且不按 0 处理，待补")
        return [name], reasons, False
    price_field = by_name.get("标价销售")
    discount_field = by_name.get("折扣")
    price_amount, _, price_reason = _value_of(price_field, rate, report_currency)
    discount_amount, _, discount_reason = _value_of(discount_field, rate, report_currency)
    reasons = []
    if price_amount is None:
        reasons.append(f"收款未提供且标价销售{price_reason}，无法推算收款")
    if discount_amount is None:
        reasons.append(f"收款未提供且折扣{discount_reason}，无法推算收款")
    return ["标价销售", "折扣"], reasons, True


def _cost_reasons(items: tuple[DeductionItem, ...], cost_fields: Iterable[str]) -> list[str]:
    """无法计值的成本项原因：不按 0 处理，列入待补。"""
    reasons = []
    by_field = {item.field: item for item in items}
    for name in cost_fields:
        item = by_field.get(name)
        if item is None or item.amount is not None:
            continue
        if item.note and item.note.startswith("金额 "):
            reasons.append(item.note)
        else:
            reasons.append(f"{name} 金额未提供，未计入且不按 0 处理，待补")
    return reasons


def _collect_extras(
    amounts: Sequence[AmountField], definitions: Sequence[FieldDefinition]
) -> tuple[str, ...]:
    """公式、收款推算与结算字段之外的费用，按首次出现顺序（先金额字段后字段定义）。"""
    extras: list[str] = []
    for name in [a.name for a in amounts] + [d.name for d in definitions]:
        if (
            name in extras
            or name in _ALL_FORMULA
            or name in _DERIVATION_FIELDS
            or name in SETTLEMENT_FIELDS
        ):
            continue
        extras.append(name)
    return tuple(extras)


def _items_by_field(items: tuple[DeductionItem, ...]) -> dict[str, DeductionItem]:
    return {item.field: item for item in items}


def build_basis_report(
    amounts: Sequence[AmountField],
    definitions: Sequence[FieldDefinition] = (),
    rate: ExchangeRate | None = None,
    report_currency: str = REPORT_CURRENCY_DEFAULT,
) -> BasisReport:
    """按 FR-042 构建四类口径报告：定义、证据来源与扣费范围表。只读。

    仅支持 USD 报告（FR-044）。目标币种无效时抛 ValueError，不产生部分报告。
    使用独立上下文，调用方的舍入方式、精度和异常陷阱不影响报告。
    """
    if not isinstance(report_currency, str) or report_currency != REPORT_CURRENCY_DEFAULT:
        raise ValueError("报告币种仅支持 USD")
    with localcontext(Context(prec=CALC_PRECISION, rounding=ROUND_HALF_EVEN)):
        return _build_report(amounts, definitions, rate, report_currency)


def _build_report(
    amounts: Sequence[AmountField],
    definitions: Sequence[FieldDefinition],
    rate: ExchangeRate | None,
    report_currency: str,
) -> BasisReport:
    names = [a.name for a in amounts]
    duplicates = sorted(n for n, count in Counter(names).items() if count > 1)
    if duplicates:
        raise ValueError(f"金额字段名称重复：{'、'.join(duplicates)}")
    by_name: dict[str, AmountField] = {a.name: a for a in amounts}

    definition_map: dict[str, FieldDefinition] = {}
    for definition in definitions:
        if definition.name in definition_map:
            raise ValueError(f"字段定义重复：{definition.name}")
        definition_map[definition.name] = definition

    extras = _collect_extras(amounts, definitions)
    pending: list[str] = []

    # —— 订单额 ——
    price_field = by_name.get("标价销售")
    order_amount, _, order_reason = _value_of(price_field, rate, report_currency)
    order_reasons: tuple[str, ...] = ()
    if order_amount is None:
        order_reasons = (f"标价销售 {order_reason}，未计入且不按 0 处理，待补",)
        pending.extend(order_reasons)

    # —— 收款基数与净实收 ——
    receipt_fields, receipt_reasons, derived = _resolve_receipt(
        by_name, rate, report_currency
    )
    refund_field = by_name.get("退款")
    refund_amount, _, refund_reason = _value_of(refund_field, rate, report_currency)
    net_reasons = list(receipt_reasons)
    if refund_amount is None:
        net_reasons.append(f"退款{refund_reason}，未计入且不按 0 处理，待补")

    net_items: list[DeductionItem] = []
    if derived:
        net_items.append(_formula_item("折扣", by_name.get("折扣"), rate, report_currency))
    net_items.append(_formula_item("退款", refund_field, rate, report_currency))
    net_table = DeductionTable(_NET_META.table_title, tuple(net_items))
    net_fields = [by_name.get(n) for n in receipt_fields] + [refund_field]
    net_value = _balance(net_fields, rate, report_currency)
    net_evidence = _evidence_with_rate(net_fields, rate, report_currency)

    # —— 贡献利润（Agent 口径） ——
    agent_items = tuple(
        [_formula_item(n, by_name.get(n), rate, report_currency) for n in AGENT_FORMULA_FIELDS]
        + [
            _extra_item(n, by_name.get(n), definition_map.get(n), _AGENT_META.closed_world, FAMILY_AGENT)
            for n in extras
        ]
    )
    agent_table = DeductionTable(_AGENT_META.table_title, agent_items)
    agent_by_field = _items_by_field(agent_items)
    # Q-046：Agent 只使用净销售，收款凭证不能替代标价或折扣。
    agent_fields = [price_field] + [by_name.get(n) for n in AGENT_FORMULA_FIELDS]
    agent_value = _balance(agent_fields, rate, report_currency)
    sales_reasons = list(order_reasons)
    if agent_by_field["折扣"].amount is None:
        sales_reasons.append(f"折扣：{agent_by_field['折扣'].note}")
    if refund_amount is None:
        sales_reasons.append(f"退款：{refund_reason}")
    agent_reasons = tuple(sales_reasons + _cost_reasons(agent_items, AGENT_COST_FIELDS))
    agent_evidence = _evidence_with_rate(agent_fields, rate, report_currency)

    # —— 贡献利润（ERP 口径） ——
    erp_items = tuple(
        [_formula_item(n, by_name.get(n), rate, report_currency) for n in ERP_FORMULA_FIELDS]
        + [
            _extra_item(n, by_name.get(n), definition_map.get(n), _ERP_META.closed_world, FAMILY_ERP)
            for n in _AGENT_ONLY_FEES + extras
        ]
    )
    erp_table = DeductionTable(_ERP_META.table_title, erp_items)
    erp_fields = net_fields + [by_name.get(n) for n in ERP_COST_FIELDS]
    erp_value = _balance(erp_fields, rate, report_currency)
    erp_reasons = tuple(net_reasons + _cost_reasons(erp_items, ERP_COST_FIELDS))
    erp_evidence = _evidence_with_rate(erp_fields, rate, report_currency)

    # —— 结算 ——
    settlement_value = None
    settlement_reasons: list[str] = []
    settlement_evidence: tuple[str, ...] = ()
    settlement_provided = any(by_name.get(n) is not None for n in SETTLEMENT_FIELDS)
    for name in SETTLEMENT_FIELDS:
        field = by_name.get(name)
        if field is None:
            continue
        amount, _, reason = _value_of(field, rate, report_currency)
        if amount is not None:
            settlement_value = amount
            settlement_evidence = _evidence_with_rate([field], rate, report_currency)
            break
        settlement_reasons.append(f"{name} {reason}，未计入且不按 0 处理，待补")
    if settlement_value is None and not settlement_reasons:
        settlement_reasons = ["未提供结算金额字段（结算金额、平台应付、平台实付），待补"]

    # —— 汇总各口径 ——
    order_meta = SCOPE_META[(SCOPE_ORDER_AMOUNT, None)]
    scopes = (
        ScopeResult(
            scope=SCOPE_ORDER_AMOUNT,
            variant=None,
            definition=order_meta.definition,
            formula=order_meta.formula,
            value=order_amount,
            currency=report_currency,
            evidence_sources=_evidence_with_rate([price_field], rate, report_currency),
            deductions=None,
            reasons=order_reasons,
        ),
        ScopeResult(
            scope=SCOPE_NET_RECEIVED,
            variant=None,
            definition=_NET_META.definition,
            formula=_NET_META.formula,
            value=net_value,
            currency=report_currency,
            evidence_sources=net_evidence,
            deductions=net_table,
            reasons=tuple(net_reasons),
        ),
        ScopeResult(
            scope=SCOPE_CONTRIBUTION,
            variant=FAMILY_AGENT,
            definition=_AGENT_META.definition,
            formula=_AGENT_META.formula,
            value=agent_value,
            currency=report_currency,
            evidence_sources=agent_evidence,
            deductions=agent_table,
            reasons=agent_reasons,
        ),
        ScopeResult(
            scope=SCOPE_CONTRIBUTION,
            variant=FAMILY_ERP,
            definition=_ERP_META.definition,
            formula=_ERP_META.formula,
            value=erp_value,
            currency=report_currency,
            evidence_sources=erp_evidence,
            deductions=erp_table,
            reasons=erp_reasons,
        ),
        ScopeResult(
            scope=SCOPE_SETTLEMENT,
            variant=None,
            definition=SCOPE_META[(SCOPE_SETTLEMENT, None)].definition,
            formula=SCOPE_META[(SCOPE_SETTLEMENT, None)].formula,
            value=settlement_value,
            currency=report_currency,
            evidence_sources=settlement_evidence,
            deductions=None,
            reasons=tuple(settlement_reasons),
        ),
    )

    # —— 未知项说明与待补清单 ——
    unknown_names = agent_table.unknown_fields
    unknown_note = "未知项未计入：" + "、".join(unknown_names) if unknown_names else None
    for name in extras:
        item = agent_by_field.get(name)
        if item is None or item.status is not DeductionStatus.UNKNOWN:
            continue
        field = by_name.get(name)
        field_definition = definition_map.get(name)
        detail = _DEFINITION_MISSING if field_definition is None else _DEFINITION_UNSET
        field_amount = field.amount if field is not None else None
        if field_amount is not None:
            currency = field.currency if field is not None else None
            currency = currency or "币种不明"
            pending.append(
                f"{name}：{detail}，金额 {fmt(field_amount)} {currency}"
                f" 未计入贡献利润（Agent 口径），待补"
            )
        else:
            pending.append(f"{name}：{detail}，未计入贡献利润（Agent 口径），待补")
    for table in (net_table, agent_table, erp_table):
        for item in table.items:
            if item.status is not DeductionStatus.UNKNOWN:
                continue
            if item.field in extras:
                continue
            if item.amount is None and item.note:
                pending.append(f"{item.field}：{item.note}")
    if settlement_value is None:
        if settlement_provided:
            pending.append(f"结算：{settlement_reasons[0]}")
        else:
            pending.append(_SETTLEMENT_PENDING)

    return BasisReport(
        scopes=scopes,
        pending=_unique(pending),
        unknown_note=unknown_note,
    )
