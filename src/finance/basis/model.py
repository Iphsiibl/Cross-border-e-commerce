"""四类金额口径的数据模型。

金额一律使用十进制 Decimal，禁止由浮点构造（ADR-0002）。
整数金额按原始分币整数解释（80 → 0.80），十进制文本与 Decimal 按主单位解释，
与 ADR-0002「输入保留原始分币整数或十进制文本」及 T-101 的分币口径一致；
汇率为比值，整数按原值解释（1 USD = 7 CNY）。

文本解析、分币转换和两位展示与精度模块共享。汇率整数仍按原值解释。

入口限制按 FR-042、Q-044、Q-048 校验原始系数位数和数量级。
计算结果可超出输入位数，换汇精度由分子与分母决定。
"""

from datetime import date
from dataclasses import dataclass
from decimal import (
    Decimal,
    InvalidOperation,
    Overflow,
    localcontext,
)
from enum import Enum
from typing import Union, cast

from .._amount import decimal_text, from_cents, round_two

# 循环商的最低精度及汇率展示精度
CALC_PRECISION = 60
# 展示与折算的十进制上下文指数边界：显式设置 Emax/Emin，越界转成明确的业务错误
CTX_EMAX = 999999
CTX_EMIN = -999999
# 入口规模上限：数量级与有效数字位数，超出即拒绝，不进入计算
MAX_MAGNITUDE = 1000
MAX_SIGNIFICANT_DIGITS = 60

# 金额入口接受的原始形态：原始分币整数、十进制文本或定点数
MoneyInput = Union[int, str, Decimal]


class DeductionStatus(str, Enum):
    """扣费范围表的三种标注（FR-042）：已扣、未扣、未知。"""

    DEDUCTED = "已扣"
    NOT_DEDUCTED = "未扣"
    UNKNOWN = "未知"


def _parse_text(text: str, field_name: str) -> Decimal:
    """解析十进制文本：仅接受普通十进制形式，其余拒绝并说明（与 T-101 同口径）。"""
    try:
        return decimal_text(text)
    except ValueError as exc:
        raise ValueError(f"{field_name} 的{exc}") from exc


def _check_scale(value: Decimal, field_name: str) -> None:
    """限制数量级与有效数字位数，避免极端值触发 decimal 原生异常。"""
    digits = value.as_tuple()
    if len(digits.digits) > MAX_SIGNIFICANT_DIGITS:
        raise ValueError(
            f"{field_name} 有效数字超过 {MAX_SIGNIFICANT_DIGITS} 位，无法安全处理"
        )
    magnitude = value.adjusted()
    if abs(magnitude) > MAX_MAGNITUDE:
        raise ValueError(
            f"{field_name} 数量级 {magnitude} 超出允许范围（±{MAX_MAGNITUDE}），无法安全处理"
        )


def to_decimal(value: MoneyInput, *, field_name: str = "金额") -> Decimal:
    """把金额输入转为 Decimal：整数按原始分币整数解释（ADR-0002、FR-045）。

    十进制文本与 Decimal 按主单位解释；拒绝布尔、浮点、非有限值与极端数量级，
    错误类型与既有非法金额一致。
    """
    if isinstance(value, bool):
        raise ValueError(f"{field_name} 不能是布尔值")
    if isinstance(value, float):
        raise ValueError(
            f"{field_name} 不能由浮点数构造，请提供分币整数、十进制字符串或 Decimal（ADR-0002）"
        )
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = from_cents(value)
    elif isinstance(value, str):
        result = _parse_text(value, field_name)
    else:
        raise TypeError(f"{field_name} 类型无效：{type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"{field_name} 不能是 NaN 或无穷大：{value!r}")
    _check_scale(result, field_name)
    return result


def to_rate(value: MoneyInput, *, field_name: str = "汇率") -> Decimal:
    """把汇率输入转为 Decimal：汇率为比值，整数按原值解释（1 USD = 7 CNY）。

    拒绝布尔、浮点、非有限值与极端数量级，错误类型与既有非法金额一致。
    """
    if isinstance(value, bool):
        raise ValueError(f"{field_name} 不能是布尔值")
    if isinstance(value, float):
        raise ValueError(
            f"{field_name} 不能由浮点数构造，请提供整数、十进制字符串或 Decimal（ADR-0002）"
        )
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        result = _parse_text(value, field_name)
    else:
        raise TypeError(f"{field_name} 类型无效：{type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"{field_name} 不能是 NaN 或无穷大：{value!r}")
    _check_scale(result, field_name)
    return result


def fmt(value: Decimal) -> str:
    """展示金额：两位小数 ROUND_HALF_UP，负零归一（FR-045 展示口径）。

    使用固定精度的局部上下文：调用方的全局十进制精度不影响展示结果。
    """
    return str(round_two(value))


def fmt_rate(rate: Decimal) -> str:
    """展示汇率：去尾零，不使用科学计数法；负零归一，越界给明确错误。

    与 fmt 一致：负零归一为 0，极端数量级不静默展开成超长文本。
    """
    if not rate.is_finite():
        raise ValueError(f"汇率不是有限值：{rate!r}")
    if rate == 0:
        # 负零归一：与 fmt 口径一致，不输出 -0
        return "0"
    if abs(rate.adjusted()) > MAX_MAGNITUDE:
        raise ValueError(f"汇率超出可处理范围：{rate!r}")
    with localcontext() as ctx:
        ctx.prec = CALC_PRECISION
        ctx.Emax = CTX_EMAX
        ctx.Emin = CTX_EMIN
        try:
            return format(rate.normalize(), "f")
        except (InvalidOperation, Overflow) as exc:
            raise ValueError(f"汇率超出可处理范围：{rate!r}") from exc


@dataclass(frozen=True)
class AmountField:
    """输入的金额字段：名称、金额、币种与来源系统（FR-042 输入）。

    金额接受原始分币整数（int）、十进制文本（str）或 Decimal；整数按
    ADR-0002 的分币整数解释，文本与 Decimal 已是主单位。构造后统一为 Decimal，
    归一后的数值用 amount 读取。
    """

    name: str
    value: MoneyInput | None
    currency: str | None = None
    source: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("金额字段名称不能为空")
        if self.value is not None:
            object.__setattr__(self, "value", to_decimal(self.value, field_name=self.name))
        if self.currency is not None:
            currency = self.currency.strip().upper()
            if not currency:
                raise ValueError(f"{self.name} 币种为空")
            object.__setattr__(self, "currency", currency)

    @property
    def amount(self) -> Decimal | None:
        """归一后的主单位金额；构造时已把 int/str 归一为 Decimal。"""
        value = self.value
        if value is None:
            return None
        return cast(Decimal, value)


@dataclass(frozen=True)
class ExchangeRate:
    """订单保存的历史汇率：1 USD = rate CNY（FR-044 方向固定）。

    usable 要求同时提供来源与日期且汇率大于 0；缺任一依据时不参与折算。
    汇率按比值解释：整数 7 表示 1 USD = 7 CNY。
    """

    rate: MoneyInput
    source: str | None = None
    as_of: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "rate", to_rate(self.rate, field_name="汇率"))

    @property
    def value(self) -> Decimal:
        """归一后的汇率数值；构造时已把 int/str 归一为 Decimal。"""
        return cast(Decimal, self.rate)

    @property
    def unusable_reason(self) -> str | None:
        parts = []
        if not isinstance(self.source, str) or not self.source.strip():
            parts.append("汇率来源缺失")
        if not isinstance(self.as_of, str) or not self.as_of.strip():
            parts.append("汇率日期缺失")
        else:
            try:
                date.fromisoformat(self.as_of)
            except ValueError:
                parts.append("汇率日期无效")
        if self.value <= 0:
            parts.append("汇率无效（须大于 0）")
        return "、".join(parts) if parts else None

    @property
    def usable(self) -> bool:
        return self.unusable_reason is None


@dataclass(frozen=True)
class FieldDefinition:
    """字段定义说明（FR-042 输入）。

    excluded_from 列出明确不计入的口径（如「贡献利润」）；未列出的字段
    若不属于既知公式，则按未知处理，不按 0 计算。
    """

    name: str
    description: str = ""
    excluded_from: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("字段定义名称不能为空")
        object.__setattr__(self, "excluded_from", tuple(self.excluded_from))


@dataclass(frozen=True)
class DeductionItem:
    """扣费范围表的一行：字段、标注、金额与说明。"""

    field: str
    status: DeductionStatus
    amount: Decimal | None
    currency: str | None
    source: str | None
    note: str | None = None


@dataclass(frozen=True)
class DeductionTable:
    """一张扣费范围表，归属于某个口径。"""

    title: str
    items: tuple[DeductionItem, ...]

    @property
    def unknown_fields(self) -> tuple[str, ...]:
        return tuple(item.field for item in self.items if item.status is DeductionStatus.UNKNOWN)


@dataclass(frozen=True)
class ScopeResult:
    """一个口径的结果：定义、公式、证据来源、数值与扣费范围表。"""

    scope: str
    variant: str | None
    definition: str
    formula: str
    value: Decimal | None
    currency: str
    evidence_sources: tuple[str, ...]
    deductions: DeductionTable | None
    reasons: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return f"{self.scope}（{self.variant}）" if self.variant else self.scope


@dataclass(frozen=True)
class BasisReport:
    """四类口径的完整报告：口径结果、待补清单与未知项说明。"""

    scopes: tuple[ScopeResult, ...]
    pending: tuple[str, ...]
    unknown_note: str | None
