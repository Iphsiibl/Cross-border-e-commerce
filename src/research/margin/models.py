"""T-206 / FR-010 利润测算结果模型与常量。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping

from finance.precision import display_percent, money_result
from research.config import (
    DEFAULT_CURRENCY,
    DEFAULT_SITE,
    SUPPORTED_CURRENCIES,
    SUPPORTED_SITES,
)
from research.score import ProfitInput

#: 首版站点与币种（Q-020、Q-087）。
DEFAULT_MARGIN_SITE = DEFAULT_SITE
DEFAULT_MARGIN_CURRENCY = DEFAULT_CURRENCY
SUPPORTED_MARGIN_SITES = SUPPORTED_SITES
SUPPORTED_MARGIN_CURRENCIES = SUPPORTED_CURRENCIES

#: 佣金默认 15%，最低 0.30 USD；15% 仅作明示估算（FR-010、Q-020）。
COMMISSION_RATE = Decimal("0.15")
MINIMUM_COMMISSION = Decimal("0.30")

#: 示例测算假设（Q-018）：仅在明确选择示例测算时代入并标注。
EXAMPLE_PRICE = Decimal("29.99")
EXAMPLE_COST = Decimal("8.50")

#: FBA 尺寸档（FR-010）。
SIZE_TIERS = ("小号标准", "大号标准", "大件超尺寸")

EXAMPLE_NOTE = "示例测算"
COMMISSION_ESTIMATE_NOTE = "佣金 15% 为估算"


class InvalidMarginInput(ValueError):
    """利润测算输入非法：拒绝并说明原因，不按 0 或默认值处理。"""


class MarginStatus(StrEnum):
    """测算状态：已测算 / 请求补充信息 / 缺项未认定实际利润。"""

    COMPLETE = "已测算"
    NEEDS_INPUT = "请求补充信息"
    INCOMPLETE = "未认定实际利润"


def _money_display(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return money_result(value).display


@dataclass(frozen=True)
class MarginEstimate:
    """FR-010 测算结果。仓储费缺省按 Q-179 明示零值假设，必需费用缺失留空。"""

    status: MarginStatus
    site: str
    currency: str
    price: Decimal | None
    cost: Decimal | None
    commission_rate: Decimal
    minimum_commission: Decimal
    commission: Decimal | None
    fba_fee: Decimal | None
    storage_fee: Decimal | None
    shipping_fee: Decimal | None
    tariff: Decimal | None
    total_fees: Decimal | None
    net_profit: Decimal | None
    profit_margin_percent: Decimal | None
    profit_margin_reason: str | None = None
    missing_fields: tuple[str, ...] = ()
    missing_reasons: tuple[str, ...] = ()
    supplement_request: str | None = None
    annotations: tuple[str, ...] = ()
    example_only: bool = False
    size_tier: str | None = None
    category: str | None = None
    effective_on: str | None = None
    fee_table_version: str | None = None
    fee_effective_from: str | None = None
    fee_effective_to: str | None = None
    weight: Decimal | None = None
    dimensions: str | None = None
    fee_table_source: str | None = None

    @property
    def complete(self) -> bool:
        """费用、净利润与利润率均已认定（售价为 0 时利润率仍为空）。"""
        return self.status is MarginStatus.COMPLETE

    def display_values(self) -> Mapping[str, str | None]:
        """FR-045 展示值：金额两位 ROUND_HALF_UP，利润率两位百分数；缺失为 None。"""
        values: dict[str, str | None] = {
            "售价": _money_display(self.price),
            "成本": _money_display(self.cost),
            "总费用": _money_display(self.total_fees),
            "佣金": _money_display(self.commission),
            "FBA 配送费": _money_display(self.fba_fee),
            "仓储费": _money_display(self.storage_fee),
            "运费": _money_display(self.shipping_fee),
            "关税": _money_display(self.tariff),
            "净利润": _money_display(self.net_profit),
            "利润率": (
                None
                if self.profit_margin_percent is None
                else display_percent(self.profit_margin_percent)
            ),
        }
        return MappingProxyType(values)

    def to_profit_input(
        self, target_margin_percent: object | None = None
    ) -> ProfitInput:
        """转成 T-207 利润维度输入；示例测算带 example_only=True，不用于真实推荐。"""
        kwargs: dict[str, object] = {
            "price": self.price,
            "product_cost": self.cost,
            "commission": self.commission,
            "fba_fee": self.fba_fee,
            "storage_fee": self.storage_fee,
            "shipping_fee": self.shipping_fee,
            "tariff": self.tariff,
            "currency": self.currency,
            "example_only": self.example_only,
        }
        if target_margin_percent is not None:
            kwargs["target_margin_percent"] = target_margin_percent
        return ProfitInput(**kwargs)


__all__ = [
    "COMMISSION_ESTIMATE_NOTE",
    "COMMISSION_RATE",
    "DEFAULT_MARGIN_CURRENCY",
    "DEFAULT_MARGIN_SITE",
    "EXAMPLE_COST",
    "EXAMPLE_NOTE",
    "EXAMPLE_PRICE",
    "MINIMUM_COMMISSION",
    "MarginEstimate",
    "MarginStatus",
    "SIZE_TIERS",
    "SUPPORTED_MARGIN_CURRENCIES",
    "SUPPORTED_MARGIN_SITES",
    "InvalidMarginInput",
]
