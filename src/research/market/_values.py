"""T-203 内部数值与文本解析工具：定点 Decimal、整数与精确开方。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction

from .models import InvalidMarketInput

_SQRT_PRECISION = 28


def is_missing(value: object) -> bool:
    """None 或空白文本视为缺失；数字 0 不是缺失。"""
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def parse_decimal(value: object, label: str) -> Decimal:
    """解析十进制数值；拒绝布尔值与二进制浮点，保留输入精度。"""
    if isinstance(value, bool) or isinstance(value, float):
        raise InvalidMarketInput(
            f"{label}无效：禁止布尔值或浮点数，请使用十进制文本、整数或 Decimal"
        )
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise InvalidMarketInput(f"{label}无效：不能为空")
        try:
            result = Decimal(text)
        except InvalidOperation as exc:
            raise InvalidMarketInput(f"{label}无效：无法解析为十进制数值") from exc
    else:
        raise InvalidMarketInput(
            f"{label}无效：仅接受十进制文本、整数或 Decimal"
        )
    if not result.is_finite():
        raise InvalidMarketInput(f"{label}无效：必须是有限数值")
    return result


def parse_non_negative_integer(value: object, label: str) -> int:
    """解析非负整数；拒绝布尔值、浮点与非整数。"""
    parsed = parse_decimal(value, label)
    if parsed < 0:
        raise InvalidMarketInput(f"{label}无效：不能为负")
    if parsed != parsed.to_integral_value():
        raise InvalidMarketInput(f"{label}无效：须为整数")
    return int(parsed)


def require_text(value: object, label: str) -> str:
    """必填文本字段：缺失或非文本时拒绝计算并说明。"""
    if is_missing(value):
        raise InvalidMarketInput(f"{label}缺失或无效")
    if not isinstance(value, str):
        raise InvalidMarketInput(f"{label}无效：须为文本")
    return value.strip()


def optional_text(value: object, label: str) -> str | None:
    """可选文本字段：缺失返回 None，非文本拒绝。"""
    if is_missing(value):
        return None
    if not isinstance(value, str):
        raise InvalidMarketInput(f"{label}无效：须为文本")
    return value.strip()


def sqrt_fraction(value: Fraction) -> Decimal:
    """精确分数的平方根，按 28 位有效数字精度输出。"""
    if value == 0:
        return Decimal("0")
    if value < 0:
        raise InvalidMarketInput("标准差计算无效：方差不能为负")
    with localcontext() as ctx:
        ctx.prec = _SQRT_PRECISION
        decimal_value = Decimal(value.numerator) / Decimal(value.denominator)
        return decimal_value.sqrt()


__all__ = [
    "is_missing",
    "optional_text",
    "parse_decimal",
    "parse_non_negative_integer",
    "require_text",
    "sqrt_fraction",
]
