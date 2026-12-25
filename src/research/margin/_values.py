"""T-206 内部数值与文本解析工具：定点 Decimal，拒绝浮点与布尔。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from .models import InvalidMarginInput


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
        raise InvalidMarginInput(
            f"{label}无效：禁止布尔值或浮点数，请使用十进制文本、整数或 Decimal"
        )
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise InvalidMarginInput(f"{label}无效：不能为空")
        try:
            result = Decimal(text)
        except InvalidOperation as exc:
            raise InvalidMarginInput(f"{label}无效：无法解析为十进制数值") from exc
    else:
        raise InvalidMarginInput(
            f"{label}无效：仅接受十进制文本、整数或 Decimal"
        )
    if not result.is_finite():
        raise InvalidMarginInput(f"{label}无效：必须是有限数值")
    return result


def parse_non_negative(value: object, label: str) -> Decimal:
    """解析非负十进制数值；负数拒绝并说明。"""
    parsed = parse_decimal(value, label)
    if parsed < 0:
        raise InvalidMarginInput(f"{label}无效：不能为负")
    return parsed


def require_text(value: object, label: str) -> str:
    """必填文本字段：缺失或非文本时拒绝并说明。"""
    if is_missing(value):
        raise InvalidMarginInput(f"{label}缺失或无效")
    if not isinstance(value, str):
        raise InvalidMarginInput(f"{label}无效：须为文本")
    return value.strip()


def optional_text(value: object, label: str) -> str | None:
    """可选文本字段：缺失返回 None，非文本拒绝。"""
    if is_missing(value):
        return None
    if not isinstance(value, str):
        raise InvalidMarginInput(f"{label}无效：须为文本")
    return value.strip()


__all__ = [
    "is_missing",
    "optional_text",
    "parse_decimal",
    "parse_non_negative",
    "require_text",
]
