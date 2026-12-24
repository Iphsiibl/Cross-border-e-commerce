"""金额入口与展示契约（ADR-0002、FR-045、FR-044）。

- 入口拒绝布尔、浮点与非有限值（NaN、Infinity、-Infinity、sNaN），不按 0 处理
- 整数按原始分币整数解释；十进制文本与 Decimal 按主单位解释（与 T-101 parse_amount 同口径）
- 文本金额语法与 T-101 的 parse_text 一致：仅接受普通十进制文本
- 展示两位 ROUND_HALF_UP、负零归一，且不随调用方的十进制精度变化
- 极端数量级在入口被拒，展示层对越界值给出明确错误
- 币种不明、不支持币种与非整除汇率的处理
- 证据来源去重保序：字段来源与汇率来源同名时不重复
"""

from decimal import Decimal, getcontext, localcontext

import pytest

from finance.basis import (
    AmountField,
    DeductionItem,
    ExchangeRate,
    ScopeResult,
    build_basis_report,
    render_report,
)
from finance.basis.model import fmt, fmt_rate

UNKNOWN = "未知"


def _items(scope: ScopeResult) -> tuple[DeductionItem, ...]:
    """取口径的扣费范围表项；表缺失即失败（同时收口 Optional）。"""
    table = scope.deductions
    assert table is not None, "该口径缺少扣费范围表"
    return table.items


def _note(item: DeductionItem) -> str:
    """取扣减项说明；缺说明即失败（同时收口 Optional）。"""
    assert item.note is not None, "扣减项缺少说明"
    return item.note


def _fmt(value: Decimal | None) -> str:
    """展示金额；金额缺失即失败（同时收口 Optional）。"""
    assert value is not None, "金额缺失"
    return fmt(value)


@pytest.fixture
def restore_precision():
    """恢复调用方的十进制精度，避免影响其他用例。"""
    context = getcontext()
    saved = context.prec
    yield context
    context.prec = saved


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "sNaN"])
def test_non_finite_amount_text_is_rejected(value):
    with pytest.raises(ValueError):
        AmountField("折扣", value, "USD")


@pytest.mark.parametrize(
    "value",
    [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"), Decimal("sNaN")],
)
def test_non_finite_amount_decimal_is_rejected(value):
    with pytest.raises(ValueError):
        AmountField("折扣", value, "USD")


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "sNaN"])
def test_non_finite_rate_text_is_rejected(value):
    with pytest.raises(ValueError):
        ExchangeRate(value, "订单保存汇率", "2026-09-01")


@pytest.mark.parametrize(
    "value", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"), Decimal("sNaN")]
)
def test_non_finite_rate_decimal_is_rejected(value):
    with pytest.raises(ValueError):
        ExchangeRate(value, "订单保存汇率", "2026-09-01")


def test_integer_amount_is_read_as_cents():
    # ADR-0002：裸整数是原始分币整数；文本与 Decimal 已是主单位
    assert AmountField("履约费", 80, "USD").amount == Decimal("0.80")
    assert AmountField("履约费", "80", "USD").amount == Decimal("80")
    assert AmountField("履约费", Decimal("80"), "USD").amount == Decimal("80")


def test_integer_rate_is_read_as_ratio():
    # 汇率是比值：7 表示 1 USD = 7 CNY，不是 0.07
    rate = ExchangeRate(7, "订单保存汇率", "2026-09-01")
    assert rate.value == Decimal("7")
    assert rate.usable
    assert fmt_rate(rate.value) == "7"


def test_bool_amount_is_rejected():
    with pytest.raises(ValueError):
        AmountField("折扣", True, "USD")


def test_bool_rate_is_rejected():
    with pytest.raises(ValueError):
        ExchangeRate(True, "订单保存汇率", "2026-09-01")


@pytest.mark.parametrize("value", [" 7 ", "7_0", "7e0"])
def test_invalid_rate_text_is_rejected(value):
    with pytest.raises(ValueError):
        ExchangeRate(value, "订单保存汇率", "2026-09-01")


@pytest.mark.parametrize("value", [" 1.0 ", "1_0", "1e2", "+1.0", ".5", "1.", "1,000", ""])
def test_text_amount_syntax_matches_precision_contract(value):
    # 与 T-101 的 parse_text 同口径：仅接受可选负号、数字与小数点形式
    with pytest.raises(ValueError):
        AmountField("折扣", value, "USD")


@pytest.mark.parametrize("value", ["1.0", "-12.34", "0", "120.5"])
def test_plain_decimal_text_is_accepted(value):
    assert AmountField("折扣", value, "USD").amount == Decimal(value)


def test_amount_with_more_digits_than_calc_precision_is_rejected():
    # 入口有效数字上限与计算精度一致：不给比计算更细的虚假精度
    with pytest.raises(ValueError) as excinfo:
        AmountField("折扣", "1" * 61, "USD")
    assert "有效数字" in str(excinfo.value)


def test_amount_within_calc_precision_is_kept_exact():
    value = "9" * 60
    assert AmountField("折扣", value, "USD").amount == Decimal(value)


def test_rate_with_more_digits_than_calc_precision_is_rejected():
    with pytest.raises(ValueError) as excinfo:
        ExchangeRate("1" * 61, "订单保存汇率", "2026-09-01")
    assert "有效数字" in str(excinfo.value)


def test_text_amount_over_magnitude_limit_is_rejected():
    # 文本语法合法，但数量级超出上限
    with pytest.raises(ValueError) as excinfo:
        AmountField("折扣", "0." + "0" * 1000 + "1", "USD")
    assert "数量级" in str(excinfo.value)


@pytest.mark.parametrize("value", ["1E+1000000", "1E-1000000"])
def test_extreme_magnitude_text_amount_is_rejected(value):
    with pytest.raises(ValueError):
        AmountField("折扣", value, "USD")


def test_extreme_magnitude_decimal_amount_is_rejected_at_entry():
    with pytest.raises(ValueError) as excinfo:
        AmountField("折扣", Decimal("1E+1000000"), "USD")
    assert "数量级" in str(excinfo.value)


def test_extreme_magnitude_rate_is_rejected_at_entry():
    with pytest.raises(ValueError) as excinfo:
        ExchangeRate(Decimal("1E+1000000"), "订单保存汇率", "2026-09-01")
    assert "数量级" in str(excinfo.value)


def test_fmt_rejects_extreme_value_with_clear_error():
    with pytest.raises(ValueError) as excinfo:
        fmt(Decimal("1E+1000000"))
    assert "超出可处理范围" in str(excinfo.value)


def test_fmt_rate_rejects_extreme_value_with_clear_error():
    with pytest.raises(ValueError) as excinfo:
        fmt_rate(Decimal("1E+1000000"))
    assert "超出可处理范围" in str(excinfo.value)


def test_fmt_rate_rejects_extreme_negative_exponent():
    # 极端负指数会展开成百万字符，不能静默返回
    with pytest.raises(ValueError) as excinfo:
        fmt_rate(Decimal("1E-1000000"))
    assert "超出可处理范围" in str(excinfo.value)


def test_fmt_rate_normalizes_negative_zero():
    # 与 fmt 一致：负零归一，不输出 -0
    assert fmt_rate(Decimal("-0.0")) == "0"
    assert fmt_rate(Decimal("0")) == "0"
    assert fmt_rate(Decimal("-0")) == "0"


def test_fmt_normalizes_negative_zero():
    assert fmt(Decimal("-0.001")) == "0.00"
    assert fmt(Decimal("0.001")) == "0.00"
    assert fmt(Decimal("-0.004")) == "0.00"


def test_fmt_handles_long_amount():
    value = Decimal("1" + "0" * 40)
    assert fmt(value) == "1" + "0" * 40 + ".00"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("1.005"), "1.01"),
        (Decimal("-1.005"), "-1.01"),
        (Decimal("2.675"), "2.68"),
    ],
)
def test_fmt_keeps_contract_values(value, expected):
    assert fmt(value) == expected


def test_fmt_ignores_caller_precision(restore_precision):
    # 12345.675 需要 7 位有效数字：直接 quantize 在 prec=4 下抛 InvalidOperation
    restore_precision.prec = 4
    assert fmt(Decimal("12345.675")) == "12345.68"
    assert fmt(Decimal("2.675")) == "2.68"


def test_conversion_ignores_caller_precision(
    first_batch_amounts, first_batch_definitions, restore_precision
):
    restore_precision.prec = 4
    rate = ExchangeRate(Decimal("6.5"), "订单保存汇率", "2026-09-01")
    report = build_basis_report(first_batch_amounts, first_batch_definitions, rate)
    cost = next(item for item in _items(report.scopes[2]) if item.field == "商品成本")
    assert _fmt(cost.amount) == "215.38"
    assert _fmt(report.scopes[2].value) == "284.62"


def test_non_integer_rate_rounds_at_the_end(first_batch_amounts, first_batch_definitions):
    rate = ExchangeRate(Decimal("6.5"), "订单保存汇率", "2026-09-01")
    report = build_basis_report(first_batch_amounts, first_batch_definitions, rate)
    cost = next(item for item in _items(report.scopes[2]) if item.field == "商品成本")
    amount = cost.amount
    assert amount is not None
    # 中间值不提前舍入，末端统一舍入（FR-045）
    assert Decimal("215.38") < amount < Decimal("215.39")
    assert _fmt(cost.amount) == "215.38"
    assert _fmt(report.scopes[2].value) == "284.62"


def test_unknown_currency_is_unknown_not_deducted(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    amounts = [
        AmountField(a.name, a.value, None if a.name == "商品成本" else a.currency, a.source)
        for a in first_batch_amounts
    ]
    report = build_basis_report(amounts, first_batch_definitions, sample_rate)
    cost = next(item for item in _items(report.scopes[2]) if item.field == "商品成本")
    assert cost.status.value == UNKNOWN
    assert cost.amount is None
    note = _note(cost)
    assert "1400.00" in note
    assert "币种不明" in note
    assert "None" not in note
    assert "None" not in render_report(report)
    assert any("商品成本" in entry for entry in report.pending)
    assert report.scopes[2].value is None


def test_unsupported_currency_is_unknown_not_deducted(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    amounts = [
        AmountField(
            a.name, a.value, "EUR" if a.name == "商品成本" else a.currency, a.source
        )
        for a in first_batch_amounts
    ]
    report = build_basis_report(amounts, first_batch_definitions, sample_rate)
    cost = next(item for item in _items(report.scopes[2]) if item.field == "商品成本")
    assert cost.status.value == UNKNOWN
    assert cost.amount is None
    note = _note(cost)
    assert "1400.00 EUR" in note
    assert "暂不支持折算" in note
    assert any("商品成本" in entry for entry in report.pending)
    assert report.scopes[2].value is None


def test_amount_field_without_value_is_unknown(first_batch_amounts, first_batch_definitions, sample_rate):
    amounts = [
        AmountField(a.name, None, a.currency, a.source) if a.name == "退款" else a
        for a in first_batch_amounts
    ]
    report = build_basis_report(amounts, first_batch_definitions, sample_rate)
    refund = next(item for item in _items(report.scopes[1]) if item.field == "退款")
    assert refund.status.value == UNKNOWN
    assert refund.amount is None
    assert "金额未提供" in _note(refund)
    assert report.scopes[1].value is None


def test_erp_evidence_contains_rate_source(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = build_basis_report(first_batch_amounts, first_batch_definitions, sample_rate)
    assert "订单保存汇率" in report.scopes[3].evidence_sources


def test_evidence_does_not_duplicate_rate_source(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    # 字段来源与汇率来源同名：证据列表不得出现重复项，且顺序固定
    amounts = [
        AmountField(
            a.name,
            a.value,
            a.currency,
            "订单保存汇率" if a.name == "商品成本" else a.source,
        )
        for a in first_batch_amounts
    ]
    report = build_basis_report(amounts, first_batch_definitions, sample_rate)
    agent_evidence = report.scopes[2].evidence_sources
    erp_evidence = report.scopes[3].evidence_sources
    assert len(agent_evidence) == len(set(agent_evidence))
    assert len(erp_evidence) == len(set(erp_evidence))
    assert "订单保存汇率" in agent_evidence
    assert "订单保存汇率" in erp_evidence
    # 去重保序：字段来源在前，汇率来源在后
    assert agent_evidence == ("订单系统", "订单保存汇率", "平台结算", "履约系统", "广告系统")
    assert erp_evidence == ("订单系统", "平台结算", "订单保存汇率")


def test_acc321_missing_discount_keeps_receipt_out_of_agent_evidence(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    # Q-046：收款凭证不能替代缺失的折扣凭证。
    amounts = [a for a in first_batch_amounts if a.name != "折扣"]
    amounts.append(AmountField("已收款", Decimal("950"), "USD", "支付网关"))
    report = build_basis_report(amounts, first_batch_definitions, sample_rate)
    agent_evidence = report.scopes[2].evidence_sources
    assert "支付网关" not in agent_evidence
    assert "来源未提供（待补）" in agent_evidence
    assert agent_evidence == (
        "订单系统",
        "来源未提供（待补）",
        "ERP",
        "平台结算",
        "履约系统",
        "广告系统",
        "订单保存汇率",
    )
    # ERP 口径仍以收款为基数
    assert "支付网关" in report.scopes[3].evidence_sources


def test_order_net_and_settlement_evidence_include_rate_source(sample_rate):
    # 三个口径都发生了 CNY → USD 折算，证据必须含汇率来源
    amounts = [
        AmountField("标价销售", Decimal("7000"), "CNY", "订单系统"),
        AmountField("折扣", Decimal("350"), "CNY", "订单系统"),
        AmountField("退款", Decimal("700"), "CNY", "订单系统"),
        AmountField("结算金额", Decimal("700"), "CNY", "平台结算"),
    ]
    report = build_basis_report(amounts, [], sample_rate)
    order = report.scopes[0]
    net = report.scopes[1]
    settlement = report.scopes[4]
    assert order.value == Decimal("1000")
    assert net.value == Decimal("850")
    assert settlement.value == Decimal("100")
    assert order.evidence_sources == ("订单系统", "订单保存汇率")
    assert net.evidence_sources == ("订单系统", "订单保存汇率")
    assert settlement.evidence_sources == ("平台结算", "订单保存汇率")


def test_report_uses_fixed_precision_under_local_context(
    first_batch_amounts, first_batch_definitions
):
    # 汇率 6.5：1400 ÷ 6.5 在 prec=4 下会被截成 215.4，可证伪
    rate = ExchangeRate(Decimal("6.5"), "订单保存汇率", "2026-09-01")
    with localcontext() as ctx:
        ctx.prec = 60
        expected_cost = Decimal("1400") / Decimal("6.5")
        expected_value = Decimal("500") - expected_cost
    with localcontext() as ctx:
        ctx.prec = 4
        report = build_basis_report(first_batch_amounts, first_batch_definitions, rate)
        cost = next(item for item in _items(report.scopes[2]) if item.field == "商品成本")
        assert cost.amount == expected_cost
        assert report.scopes[2].value == expected_value


@pytest.mark.parametrize("source, day", [("  ", "2024-02-29"), ("ERP", "2026-02-30"), ("ERP", " ")])
def test_invalid_rate_evidence_prevents_conversion(source, day):
    rate = ExchangeRate(7, source, day)
    assert not rate.usable
    report = build_basis_report([AmountField("标价销售", "700", "CNY", "ERP")], rate=rate)
    assert report.scopes[0].value is None
    assert report.scopes[0].reasons
    assert ExchangeRate(7, "ERP", "2024-02-29").usable


def test_invalid_amount_text_is_redacted():
    with pytest.raises(ValueError) as exc:
        AmountField("退款", "TEST_SECRET")
    assert "TEST_SECRET" not in str(exc.value)


def test_duplicate_fields_reported_once_in_sorted_order():
    fields = [AmountField(name, "1") for name in ("B", "A", "B", "A", "A")]
    with pytest.raises(ValueError, match="重复：A、B$"):
        build_basis_report(fields)


@pytest.mark.parametrize("value", [Decimal("9" * 60), Decimal("1E-1000"), Decimal("1E+1000")])
def test_acc320_inclusive_amount_and_rate_limits(value):
    assert AmountField("退款", value, "USD").amount == value
    assert ExchangeRate(value, "ERP", "2026-09-01").value == value


@pytest.mark.parametrize("value, reason", [
    (Decimal("9" * 61), "有效数字"),
    (Decimal("1E-1001"), "数量级"),
    (Decimal("1E+1001"), "数量级"),
])
def test_acc320_reject_out_of_range_amount_and_rate(value, reason):
    with pytest.raises(ValueError, match=reason):
        AmountField("退款", value, "USD")
    with pytest.raises(ValueError, match=reason):
        ExchangeRate(value, "ERP", "2026-09-01")


@pytest.mark.parametrize("paid", [900, 950, 1000])
def test_agent_uses_sales_even_when_receipts_differ(first_batch_amounts, sample_rate, paid):
    fields = [f for f in first_batch_amounts if f.name != "折扣"]
    fields.extend([AmountField("折扣", "50", "USD", "折扣凭证"),
                   AmountField("已收款", str(paid), "USD", "支付网关")])
    _, net, agent, erp, _ = build_basis_report(fields, rate=sample_rate).scopes
    assert net.value == paid - 100
    assert agent.value == 300
    assert erp.value == paid - 420
    assert "净销售" in agent.formula
    assert "折扣凭证" in agent.evidence_sources
    assert "支付网关" not in agent.evidence_sources
    assert "支付网关" in erp.evidence_sources
    assert "折扣凭证" not in erp.evidence_sources


@pytest.mark.parametrize("large", [Decimal("1E59"), Decimal("1E1000")])
def test_exact_cancellation_in_all_three_balances(large):
    fields = [AmountField(name, value, "USD", "ERP") for name, value in [
        ("标价销售", large), ("折扣", "0.01"), ("退款", large),
        ("商品成本", "0"), ("平台费", "0"), ("履约费", "0"), ("广告费", "0")]]
    scopes = build_basis_report(fields).scopes
    assert [s.value for s in scopes[1:4]] == [Decimal("-0.01")] * 3


def test_cost_sum_preserves_small_charges():
    large = Decimal("1E1000")
    fields = [AmountField(name, value, "USD", "ERP") for name, value in [
        ("标价销售", large), ("折扣", "0"), ("退款", "0"),
        ("商品成本", large), ("平台费", "0.01"), ("履约费", "0.02"), ("广告费", "0")]]
    scopes = build_basis_report(fields).scopes
    assert scopes[2].value == Decimal("-0.03")
    assert scopes[3].value == Decimal("-0.01")


@pytest.mark.parametrize("field", ["标价销售", "折扣"])
def test_receipt_cannot_hide_unusable_sales_conversion(first_batch_amounts, field):
    fields = [AmountField(f.name, f.value, "CNY" if f.name == field else "USD", f.source)
              for f in first_batch_amounts]
    fields.append(AmountField("已收款", "900", "USD", "支付网关"))
    _, net, agent, erp, _ = build_basis_report(fields).scopes
    assert agent.value is None
    assert "汇率" in "".join(agent.reasons)
    assert "支付网关" not in agent.evidence_sources
    assert net.value == 800 and erp.value is not None


def _converted_report(price, costs, rate="6"):
    fields = [AmountField(name, value, "USD", "订单") for name, value in [
        ("标价销售", price), ("折扣", "0"), ("退款", "0"), ("广告费", "0")]]
    fields.extend(AmountField(name, value, "CNY", "ERP") for name, value in
                  zip(("商品成本", "平台费", "履约费"), costs, strict=True))
    return build_basis_report(fields, rate=ExchangeRate(rate, "订单汇率", "2026-09-01"))


@pytest.mark.parametrize("price,costs,expected,shown", [
    ("1.01", ("2.02", "2.02", "1.99"), "0.005", "0.01"),
    ("1.00", ("2.00", "2.00", "2.03"), "-0.005", "-0.01"),
])
def test_acc322_convert_combined_charges_at_final_midpoint(price, costs, expected, shown):
    report = _converted_report(price, costs)
    agent = report.scopes[2]
    assert agent.value == Decimal(expected)
    assert f"{agent.label} {shown} USD" in render_report(report)
    assert "订单汇率" in agent.evidence_sources
    assert all("CNY" in item.note for item in _items(agent) if item.field in {"商品成本", "平台费", "履约费"})


def test_acc322_erp_and_net_keep_original_currency_until_final_division():
    amounts = [AmountField("已收款", "1.01", "USD", "支付")]
    amounts += [AmountField(k, v, "CNY", "ERP") for k, v in
                [("退款", "2.02"), ("商品成本", "2.02"), ("平台费", "1.99")]]
    rate = ExchangeRate(6, "订单汇率", "2026-09-01")
    assert build_basis_report(amounts, rate=rate).scopes[3].value == Decimal("0.005")
    amounts = [AmountField(k, v, "CNY", "ERP") for k, v in
               [("标价销售", "8.05"), ("折扣", "4.01"), ("退款", "4.01")]]
    assert build_basis_report(amounts, rate=rate).scopes[1].value == Decimal("0.005")


def test_acc322_concurrent_contexts_do_not_round_large_exact_conversion():
    from concurrent.futures import ThreadPoolExecutor
    from decimal import Inexact, ROUND_UP, ROUND_DOWN
    from threading import Barrier

    barrier = Barrier(4)
    def run(i):
        with localcontext() as ctx:
            ctx.prec = 4
            ctx.rounding = ROUND_UP if i % 2 else ROUND_DOWN
            ctx.traps[Inexact] = i > 1
            barrier.wait(timeout=10)
            agent = _converted_report("0", ("9" * 60, "0", "0"), "8").scopes[2]
            repeated = _converted_report("1.01", ("2.02", "2.02", "1.99")).scopes[2]
            return agent.value, repeated.value

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run, range(4)))
    assert results == [(Decimal("-124" + "9" * 57 + ".875"), Decimal("0.005"))] * 4


@pytest.mark.parametrize("missing", [("标价销售",), ("折扣",), ("标价销售", "折扣")])
@pytest.mark.parametrize("explicit_null", [True, False])
def test_acc321_pending_names_each_missing_input_once(first_batch_amounts, sample_rate, missing, explicit_null):
    fields = [f for f in first_batch_amounts if f.name not in missing]
    if explicit_null:
        fields.extend(AmountField(name, None, "USD", "订单") for name in missing)
    fields.append(AmountField("已收款", "950", "USD", "支付网关"))
    report = build_basis_report(fields, rate=sample_rate)
    checklist = render_report(report).split("待补清单：")[-1]
    for name in missing:
        assert sum(name in row for row in report.pending) == 1
        assert checklist.count(name) == 1
        assert any(name in reason for reason in report.scopes[2].reasons)


def test_acc320_coefficient_includes_trailing_zeros():
    for value in ("1" + "0" * 60, Decimal("1" + "0" * 60)):
        with pytest.raises(ValueError, match="有效数字"):
            AmountField("退款", value)
        with pytest.raises(ValueError, match="有效数字"):
            ExchangeRate(value)
    assert AmountField("退款", Decimal("1E60")).amount == Decimal("1E60")
    assert ExchangeRate(Decimal("1E60")).value == Decimal("1E60")


@pytest.mark.parametrize("target", [None, "", "   ", "EUR", "CNY", 123])
def test_unsupported_report_currency_rejected_before_conversion(target, sample_rate):
    fields = [AmountField("标价销售", "700", "CNY", "ERP")]
    with pytest.raises(ValueError, match="报告币种"):
        build_basis_report(fields, rate=sample_rate, report_currency=target)


def test_missing_input_and_report_currency_do_not_match(first_batch_amounts):
    fields = [AmountField(f.name, f.value, None, f.source) for f in first_batch_amounts]
    with pytest.raises(ValueError, match="报告币种"):
        build_basis_report(fields, report_currency=None)
    report = build_basis_report(fields, report_currency="USD")
    for scope in report.scopes[:4]:
        assert scope.value is None
        assert any("币种不明" in reason for reason in scope.reasons)


def test_explicit_usd_matches_default_report(first_batch_amounts, sample_rate):
    report = build_basis_report(first_batch_amounts, rate=sample_rate, report_currency="USD")
    assert report == build_basis_report(first_batch_amounts, rate=sample_rate)
    assert report.scopes[2].value == Decimal("300")
