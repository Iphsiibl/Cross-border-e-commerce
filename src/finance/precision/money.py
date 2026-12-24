"""分币与展示舍入（FR-045 / T-101）。

跨模块金额精度约定见 docs/architecture/decisions/0002-money-contract.md：
- 输入保留原始分币整数或十进制文本，禁止从浮点构造金额；
- 中间值一律 Decimal 全精度，不做浮点中间计算；
- 金额与百分数展示两位，统一 ROUND_HALF_UP（中点远离零）；
- 阈值比较使用未舍入值，比率可按正分母交叉相乘比较；
- JSON 比率仅展示，不用于记账。
模块为只读纯函数，无共享可变状态，可安全并发调用。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, Inexact, MAX_EMAX, MIN_EMIN, ROUND_DOWN, Rounded, localcontext
from fractions import Fraction
from math import isfinite
from typing import Iterable, Optional, Union

from .._amount import decimal_text, exact_sum, from_cents, round_two

_RATIO_PRECISION = 60  # 循环小数至少保留的有效位数
_DISPLAY_NOTE = "仅展示，不用于记账"

MoneyInput = Union[int, str, Decimal]


class MoneyFormatError(ValueError):
    """金额输入非法：拒绝并说明原因，不按 0 处理。"""


@dataclass(frozen=True)
class Money:
    """已解析金额。exact 为主单位定点值，raw 保留原始输入（原始分币整数先保留）。"""

    exact: Decimal
    origin: str
    raw: MoneyInput


@dataclass(frozen=True)
class MoneyResult:
    """最终金额输出。exact 全精度中间值，display 两位展示，cents 与展示一致的分币整数。"""

    exact: Decimal
    display: str
    cents: int


def _ensure_decimal(label: str, value: object) -> Decimal:
    if isinstance(value, Decimal) and value.is_finite():
        return value
    raise MoneyFormatError(f"非法{label}：只能接受有限的 Decimal 定点值")


def _round_two(value: Decimal) -> Decimal:
    """ROUND_HALF_UP 保留两位；结果为零时去掉负号，避免输出 -0.00。"""
    _ensure_decimal("金额", value)
    try:
        return round_two(value)
    except ValueError as exc:
        raise MoneyFormatError(str(exc)) from exc


def parse_cents(value: int) -> Money:
    """解析原始分币整数（单位：分）。原值先保留，按精确构造转为主单位定点值。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise MoneyFormatError("非法金额：分币整数须为 int，布尔值不是金额")
    exact = from_cents(value)
    return Money(exact=exact, origin="cents", raw=value)


def parse_text(text: str) -> Money:
    """解析十进制文本金额（主单位）。仅接受普通十进制文本，其余拒绝并说明。"""
    try:
        return Money(exact=decimal_text(text), origin="text", raw=text)
    except ValueError as exc:
        raise MoneyFormatError(str(exc)) from exc


def parse_amount(value: MoneyInput) -> Money:
    """按类型分派解析：int 按分币整数、str 按十进制文本、Decimal 原样保留，其余拒绝。"""
    if isinstance(value, bool):
        raise MoneyFormatError("非法金额：布尔值不是金额")
    if isinstance(value, int):
        return parse_cents(value)
    if isinstance(value, str):
        return parse_text(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise MoneyFormatError("非法金额：NaN 或无穷大不能作为金额")
        return Money(exact=value, origin="decimal", raw=value)
    if isinstance(value, float):
        raise MoneyFormatError(
            "非法金额：浮点数带二进制误差，禁止从浮点构造金额，"
            "请改用分币整数或十进制文本"
        )
    raise MoneyFormatError("非法金额：仅接受分币整数、十进制文本或 Decimal")


def sum_amounts(values: Iterable[Union[Decimal, Money]]) -> Decimal:
    """精确求和：全程 Decimal 高精度上下文，不做浮点中间计算；空集返回 0。"""
    return exact_sum(
        _ensure_decimal("金额", item.exact if isinstance(item, Money) else item)
        for item in values
    )


def money_result(amount: Union[Decimal, Money]) -> MoneyResult:
    """统一舍入输出：ROUND_HALF_UP 两位展示，并给出与展示一致的分币整数。"""
    exact = amount.exact if isinstance(amount, Money) else amount
    rounded = _round_two(exact)
    parts = rounded.as_tuple()
    cents = int(Decimal((parts.sign, parts.digits, 0)))
    return MoneyResult(exact=exact, display=str(rounded), cents=cents)


def display_percent(percent: Decimal) -> str:
    """百分数展示：两位 ROUND_HALF_UP，负零归一，附 % 后缀。"""
    return f"{_round_two(percent)}%"


def meets_threshold(value: Decimal, threshold: Decimal) -> bool:
    """未舍入精确比较：value >= threshold 判定为达到。"""
    _ensure_decimal("比较值", value)
    _ensure_decimal("阈值", threshold)
    return value >= threshold


def ratio_percent(numerator: Decimal, denominator: Decimal) -> Optional[Decimal]:
    """按百分点计算。有限小数保留原值，循环小数的阈值判断用 ratio_meets_threshold。"""
    _ensure_decimal("分子", numerator)
    _ensure_decimal("分母", denominator)
    if denominator <= 0:
        return None
    with localcontext() as ctx:
        # 有限商约分后的分母仅含 2 和 5。d 位分母中任一因子的次数小于 4d。
        # 循环商向零截断到至少千分位，避免在两位展示前提前越过 0.005 中点。
        ctx.prec = max(
            _RATIO_PRECISION,
            len(numerator.as_tuple().digits) + 4 * len(denominator.as_tuple().digits) + 2,
            numerator.adjusted() - denominator.adjusted() + 6,
        )
        ctx.Emax, ctx.Emin = MAX_EMAX, MIN_EMIN
        ctx.rounding = ROUND_DOWN
        ctx.traps[Inexact] = ctx.traps[Rounded] = False
        return numerator * 100 / denominator


def ratio_meets_threshold(
    numerator: Decimal, denominator: Decimal, threshold_percent: Decimal
) -> Optional[bool]:
    """正分母交叉相乘比较：numerator × 100 >= threshold × denominator；分母 <= 0 返回 None。"""
    _ensure_decimal("分子", numerator)
    _ensure_decimal("分母", denominator)
    _ensure_decimal("阈值", threshold_percent)
    if denominator <= 0:
        return None
    with localcontext() as ctx:
        ctx.Emax, ctx.Emin = MAX_EMAX, MIN_EMIN
        ctx.traps[Inexact] = True
        ctx.prec = max(
            len(numerator.as_tuple().digits) + 3,
            len(threshold_percent.as_tuple().digits) + len(denominator.as_tuple().digits),
        )
        return numerator * 100 >= threshold_percent * denominator


def fraction_decimal(value: Fraction) -> Decimal:
    """将精确比值转成 Decimal，保留最终两位展示需要的精度。"""
    # ratio_percent 会乘以 100，此处扩大分母以保留原单位。
    result = ratio_percent(Decimal(value.numerator), Decimal(value.denominator * 100))
    assert result is not None
    return result


def ratio_json(percent: Decimal) -> dict:
    """JSON 比率展示字段：两位展示值转浮点，并标注仅展示、不用于金额记账。"""
    _ensure_decimal("比率", percent)
    display_value = _round_two(percent)
    number = float(display_value)
    if not isfinite(number):
        raise MoneyFormatError("比率超出 JSON 有限浮点数范围")
    return {"value": number, "unit": "%", "note": _DISPLAY_NOTE}
