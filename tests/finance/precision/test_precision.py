"""T-101 分币与展示舍入的行为断言（FR-045 / ACC-309～311）。

先于实现编写：运行 ``python -m pytest -q tests/finance/precision`` 应先失败，
实现后全部通过。用例按 ACC 编号分组标识，覆盖正常、失败、边界与并发场景。
依据 specs/assets/FR-045.yaml 与 docs/architecture/decisions/0002-money-contract.md：
分币整数与十进制文本进入定点运算，展示统一 ROUND_HALF_UP 两位，阈值比较用未舍入值。
"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from finance.precision import (
    MoneyFormatError,
    display_percent,
    meets_threshold,
    money_result,
    parse_amount,
    parse_cents,
    parse_text,
    ratio_json,
    ratio_meets_threshold,
    ratio_percent,
    sum_amounts,
)

# ---------------------------------------------------------------------------
# ACC-309　字符串金额相加、±1.005 中点、2.675、非法输入拒绝并说明
# ---------------------------------------------------------------------------


def test_acc309_text_amounts_sum_displays_two_places():
    result = money_result(sum_amounts([parse_text("0.1").exact, parse_text("0.2").exact]))
    assert result.exact == Decimal("0.3")
    assert result.display == "0.30"
    assert result.cents == 30


def test_acc309_midpoint_rounds_half_up_away_from_zero():
    assert money_result(parse_text("1.005").exact).display == "1.01"
    assert money_result(parse_text("-1.005").exact).display == "-1.01"


def test_acc309_decimal_2_675_displays_2_68():
    result = money_result(parse_text("2.675").exact)
    assert result.display == "2.68"
    assert result.cents == 268


@pytest.mark.parametrize(
    "bad",
    ["abc", "", " 1.0", "1.0 ", "1e5", "1,005", ".5", "1.", "NaN", "Infinity", "--1", "１.５"],
)
def test_acc309_invalid_text_rejected_with_reason(bad):
    with pytest.raises(MoneyFormatError) as excinfo:
        parse_text(bad)
    assert "金额" in str(excinfo.value)


def test_acc309_invalid_amount_is_not_silently_zero():
    with pytest.raises(MoneyFormatError):
        parse_amount("abc")


# ---------------------------------------------------------------------------
# 输入解析：显式入口、类型分派与拒绝
# ---------------------------------------------------------------------------


def test_parse_amount_dispatches_cents_text_and_decimal():
    assert parse_amount("1.005").exact == Decimal("1.005")
    assert parse_amount(30).exact == Decimal("0.30")
    assert parse_amount(Decimal("2.675")).exact == Decimal("2.675")


def test_float_input_rejected_because_binary_float_is_forbidden():
    with pytest.raises(MoneyFormatError) as excinfo:
        parse_amount(1.5)
    assert "浮点" in str(excinfo.value)


@pytest.mark.parametrize("bad", [True, False, None, ["0.1"], {"amount": "1"}, object()])
def test_non_money_types_rejected(bad):
    with pytest.raises(MoneyFormatError):
        parse_amount(bad)


def test_non_finite_decimal_rejected():
    with pytest.raises(MoneyFormatError):
        parse_amount(Decimal("NaN"))
    with pytest.raises(MoneyFormatError):
        parse_amount(Decimal("-Infinity"))


def test_parse_cents_rejects_bool_and_non_int():
    with pytest.raises(MoneyFormatError):
        parse_cents(True)
    with pytest.raises(MoneyFormatError):
        parse_cents("30")
    with pytest.raises(MoneyFormatError):
        parse_cents(1.0)


def test_parse_text_rejects_non_string():
    with pytest.raises(MoneyFormatError):
        parse_text(30)


# ---------------------------------------------------------------------------
# 原始分币整数先保留（FR-045 业务规则）
# ---------------------------------------------------------------------------


def test_cents_input_is_preserved_and_converted_exactly():
    money = parse_cents(30)
    assert money.raw == 30
    assert money.exact == Decimal("0.30")
    result = money_result(money)
    assert result.display == "0.30"
    assert result.cents == 30


def test_negative_cents():
    money = parse_cents(-150)
    assert money.raw == -150
    assert money.exact == Decimal("-1.50")
    assert money_result(money).display == "-1.50"
    assert money_result(money).cents == -150


def test_large_cents_stay_exact():
    big = 10**15
    result = money_result(parse_cents(big))
    assert result.cents == big
    assert result.display == "10000000000000.00"


# ---------------------------------------------------------------------------
# 舍入与求和边界
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "display", "cents"),
    [
        ("0.004", "0.00", 0),
        ("0.005", "0.01", 1),
        ("-0.004", "0.00", 0),
        ("-0.005", "-0.01", -1),
        ("-1.004", "-1.00", -100),
        ("0", "0.00", 0),
        ("-0", "0.00", 0),
    ],
)
def test_rounding_boundaries(text, display, cents):
    result = money_result(parse_text(text).exact)
    assert result.display == display
    assert result.cents == cents


def test_sum_amounts_is_exact_and_empty_is_zero():
    total = sum_amounts(
        [parse_text("0.1").exact, parse_text("0.2").exact, parse_text("0.3").exact]
    )
    assert total == Decimal("0.6")
    assert money_result(total).display == "0.60"
    assert sum_amounts([]) == Decimal(0)
    assert money_result(sum_amounts([])).display == "0.00"


def test_sum_accepts_money_and_decimal_mixed():
    total = sum_amounts([parse_cents(100), parse_text("0.5").exact])
    assert total == Decimal("1.50")


# ---------------------------------------------------------------------------
# ACC-310　阈值比较与展示舍入分离
# ---------------------------------------------------------------------------


def test_acc310_below_threshold_exact_but_display_two_places():
    exact = Decimal("35.2949")
    assert display_percent(exact) == "35.29%"
    assert meets_threshold(exact, Decimal("35.295")) is False


def test_acc310_at_threshold_exact_reached_and_display_rounds_up():
    exact = Decimal("35.2950")
    assert display_percent(exact) == "35.30%"
    assert meets_threshold(exact, Decimal("35.295")) is True


def test_acc310_ratio_cross_multiplication_matches_value_comparison():
    assert ratio_meets_threshold(Decimal("352.95"), Decimal("1000"), Decimal("35.295")) is True
    assert ratio_percent(Decimal("352.95"), Decimal("1000")) == Decimal("35.295")
    exact = ratio_percent(Decimal("300"), Decimal("850"))
    assert display_percent(exact) == "35.29%"
    assert ratio_meets_threshold(Decimal("300"), Decimal("850"), Decimal("35.295")) is False
    assert meets_threshold(exact, Decimal("35.295")) == ratio_meets_threshold(
        Decimal("300"), Decimal("850"), Decimal("35.295")
    )


def test_ratio_helpers_return_none_for_non_positive_denominator():
    assert ratio_percent(Decimal("300"), Decimal("0")) is None
    assert ratio_percent(Decimal("300"), Decimal("-5")) is None
    assert ratio_meets_threshold(Decimal("300"), Decimal("0"), Decimal("35.295")) is None


def test_display_percent_boundaries():
    assert display_percent(Decimal("35.295")) == "35.30%"
    assert display_percent(Decimal("-35.295")) == "-35.30%"
    assert display_percent(Decimal("-0.001")) == "0.00%"
    assert display_percent(Decimal("0")) == "0.00%"


# ---------------------------------------------------------------------------
# ACC-311　中间全精度、展示与分币一致、JSON 比率标注仅展示
# ---------------------------------------------------------------------------


def test_acc311_intermediate_precision_kept_and_output_consistent():
    result = money_result(sum_amounts([parse_text("0.1").exact, parse_text("0.2").exact]))
    assert result.exact == Decimal("0.3")
    assert Decimal(result.display) * 100 == result.cents


@pytest.mark.parametrize(
    "text", ["0.1", "1.005", "-1.005", "2.675", "-0.001", "123.456", "-99.999", "0"]
)
def test_acc311_display_times_hundred_equals_cents_for_all_outputs(text):
    result = money_result(parse_text(text).exact)
    assert result.exact == Decimal(text)
    assert Decimal(result.display) * 100 == result.cents


def test_acc311_json_ratio_is_display_only_with_annotation():
    payload = ratio_json(Decimal("35.294117647058823529"))
    assert payload["note"] == "仅展示，不用于记账"
    assert payload["unit"] == "%"
    assert isinstance(payload["value"], float)
    assert payload["value"] == 35.29
    import json

    json.dumps(payload)


# ---------------------------------------------------------------------------
# 并发与只读（FR-045 并发与副作用：只读）
# ---------------------------------------------------------------------------


def test_concurrent_calls_are_read_only_and_deterministic():
    def compute(_: int) -> tuple:
        return (
            money_result(parse_text("2.675").exact).display,
            money_result(parse_text("-1.005").exact).cents,
            display_percent(Decimal("35.2950")),
            ratio_percent(Decimal("300"), Decimal("850")),
            ratio_meets_threshold(Decimal("352.95"), Decimal("1000"), Decimal("35.295")),
            sum_amounts([parse_text("0.1").exact, parse_text("0.2").exact]),
        )

    reference = compute(0)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(compute, range(40)))
    assert outcomes == [reference] * 40

    money = parse_text("2.675")
    before = money.exact
    money_result(money)
    sum_amounts([money])
    assert money.exact == before


def test_money_is_immutable():
    money = parse_text("1.005")
    with pytest.raises(AttributeError):
        money.exact = Decimal("9")


def test_large_amount_retains_cents_and_small_addends():
    whole = "1" + "0" * 199
    amount = Decimal(whole + ".01")
    assert money_result(amount).cents == 10**201 + 1
    assert sum_amounts([Decimal(whole), Decimal(".01"), Decimal("-" + whole)]) == Decimal(".01")


def test_threshold_beyond_200_digits():
    assert ratio_meets_threshold(Decimal(1), Decimal(1), Decimal("100." + "0"*200 + "1")) is False


@pytest.mark.parametrize("fn", [parse_text, parse_amount, money_result, lambda x: sum_amounts([x])])
def test_invalid_amount_redacted(fn):
    with pytest.raises(MoneyFormatError) as exc:
        fn("TEST_SECRET")
    assert "TEST_SECRET" not in str(exc.value)


@pytest.mark.parametrize("sign", ["", "-"])
def test_ratio_keeps_terminating_digits_and_rounds_only_once(sign):
    value = Decimal(sign + "35.294" + "9" * 65)
    percent = ratio_percent(value, Decimal(100))
    assert percent == value
    assert display_percent(percent) == sign + "35.29%"
    assert ratio_json(percent)["value"] == float(sign + "35.29")


@pytest.mark.parametrize("sign", [1, -1])
def test_repeating_ratio_near_midpoint(sign):
    # 35.295 减去一个极小的循环小数，精确结果仍在中点内侧。
    n = 3 * 10**80
    numerator = Decimal(sign * (35295 * n - 1))
    denominator = Decimal(100000 * n)
    percent = ratio_percent(numerator, denominator)
    assert display_percent(percent) == ("-" if sign < 0 else "") + "35.29%"


@pytest.mark.parametrize("value", ["1E309", "-1E309"])
def test_json_rejects_nonfinite_float_conversion(value):
    with pytest.raises(MoneyFormatError, match="JSON"):
        ratio_json(Decimal(value))


def test_json_accepts_finite_values_under_strict_serialization():
    import json

    payload = ratio_json(Decimal("1E308"))
    assert json.loads(json.dumps(payload, allow_nan=False))["value"] == 1e308
