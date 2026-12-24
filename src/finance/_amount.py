"""金额口径和精度模块共同使用的十进制转换，不包含业务输入上限。"""

import re
from collections.abc import Iterable
from decimal import (
    MAX_EMAX, MIN_EMIN, ROUND_HALF_UP, Context, Decimal, Inexact, InvalidOperation, localcontext,
)

_TEXT_PATTERN = re.compile(r"-?[0-9]+(\.[0-9]+)?")


def decimal_text(text: str) -> Decimal:
    if not isinstance(text, str) or not _TEXT_PATTERN.fullmatch(text):
        raise ValueError("金额文本仅接受可选负号、数字与小数点，不按 0 处理")
    return Decimal(text)


def from_cents(value: int) -> Decimal:
    parts = Decimal(value).as_tuple()
    return Decimal((parts.sign, parts.digits, -2))


def round_two(value: Decimal) -> Decimal:
    if not value.is_finite():
        raise ValueError("金额必须是有限值")
    with localcontext(Context(prec=max(4, value.adjusted() + 4))):
        try:
            rounded = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except InvalidOperation as exc:
            raise ValueError("金额超出可处理范围") from exc
    return rounded.copy_abs() if not rounded else rounded


def exact_sum(values: Iterable[Decimal]) -> Decimal:
    """对齐最低小数位，保留最高位和一次进位。调用方提供有限定点值。"""
    total = Decimal(0)
    with localcontext() as ctx:
        ctx.Emax, ctx.Emin = MAX_EMAX, MIN_EMIN
        ctx.traps[Inexact] = True
        for value in values:
            high = max(total.adjusted(), value.adjusted())
            low = min(total.as_tuple().exponent, value.as_tuple().exponent)
            ctx.prec = high - low + 2
            total += value
    return total
