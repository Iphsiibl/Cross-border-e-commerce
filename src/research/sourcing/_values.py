"""T-205 内部数值与文本解析工具：严格十进制、入口精度与格式校验。

金额与汇率入口遵循 ADR-0002：接受十进制文本、整数或 Decimal，拒绝二进制
浮点与布尔值；有效数字最多 60 位（尾随零计入，Q-048），十进制数量级限
±1000（含两端）。整数按原值解释（供应商报价 30 表示 30），不按分币拆分。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from .models import SourcingError

MAX_SIGNIFICANT_DIGITS = 60
MAX_MAGNITUDE = 1000


def _base_decimal(
    value: object, label: str, error_cls: type[SourcingError]
) -> Decimal:
    if isinstance(value, bool):
        raise error_cls(f"{label}无效：不能是布尔值")
    if isinstance(value, float):
        raise error_cls(
            f"{label}无效：禁止使用浮点数，请提供十进制文本、整数或 Decimal（ADR-0002）"
        )
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise error_cls(f"{label}无效：不能为空")
        try:
            result = Decimal(text)
        except (InvalidOperation, ValueError):
            raise error_cls(f"{label}无效：无法解析为十进制数值") from None
    else:
        raise error_cls(f"{label}无效：仅接受十进制文本、整数或 Decimal")
    if not result.is_finite():
        raise error_cls(f"{label}无效：必须是有限数值")
    return result


def _check_scale(
    value: Decimal, label: str, error_cls: type[SourcingError]
) -> None:
    digits = value.as_tuple().digits
    if len(digits) > MAX_SIGNIFICANT_DIGITS:
        raise error_cls(
            f"{label}有效数字超过 {MAX_SIGNIFICANT_DIGITS} 位，无法安全处理"
        )
    magnitude = value.adjusted()
    if abs(magnitude) > MAX_MAGNITUDE:
        raise error_cls(
            f"{label}数量级 {magnitude} 超出允许范围（±{MAX_MAGNITUDE}），无法安全处理"
        )


def parse_money(
    value: object,
    label: str,
    error_cls: type[SourcingError],
    *,
    positive: bool = False,
    non_negative: bool = False,
) -> Decimal:
    """解析金额/汇率入口值并施加 ADR-0002 入口精度限制。"""
    result = _base_decimal(value, label, error_cls)
    if positive and result <= 0:
        raise error_cls(f"{label}无效：必须大于 0")
    if non_negative and result < 0:
        raise error_cls(f"{label}无效：不能为负")
    _check_scale(result, label, error_cls)
    return result


def parse_non_negative_int(
    value: object, label: str, error_cls: type[SourcingError]
) -> int:
    """解析非负整数计数；拒绝布尔值、浮点与文本。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise error_cls(f"{label}无效：须为非负整数")
    if value < 0:
        raise error_cls(f"{label}无效：不能为负")
    return value


def parse_positive_int(
    value: object, label: str, error_cls: type[SourcingError]
) -> int:
    """解析正整数计数；拒绝布尔值、浮点与文本。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise error_cls(f"{label}无效：须为正整数")
    if value <= 0:
        raise error_cls(f"{label}无效：必须大于 0")
    return value


def require_text(
    value: object, label: str, error_cls: type[SourcingError]
) -> str:
    """必填文本字段：缺失、空白或非文本时拒绝并说明。"""
    if not isinstance(value, str) or not value.strip():
        raise error_cls(f"{label}必须为非空文本")
    return value.strip()


__all__ = [
    "MAX_MAGNITUDE",
    "MAX_SIGNIFICANT_DIGITS",
    "parse_money",
    "parse_non_negative_int",
    "parse_positive_int",
    "require_text",
]
