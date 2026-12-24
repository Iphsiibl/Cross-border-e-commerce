"""T-205 / FR-009、FR-011 关键词研究与供应商寻源的只读数据模型。

规则来源：specs/assets/FR-009.yaml、FR-011.yaml 与 S-001 §8.1.9、§8.1.11、
§14.1.1；已确认口径 Q-006（作为 FR-003 依赖纳入）、Q-016（首版仅使用获准的
离线样本）、Q-021（词长按英文空白分词计数、中文标未知；跨币种保留原报价并
仅在可比时折算）；Q-142～Q-145（MOQ 与最低金额含端点、供应商身份域、
汇率方向与追溯要素、合规未知处理）。

- 全部对象不可变（frozen dataclass），函数只读、确定性，可安全并发调用；
- 金额与汇率入口遵循 ADR-0002：拒绝浮点与布尔，最多 60 位有效数字、十进制
  数量级限 ±1000（尾随零计入有效数字，Q-048）；
- 金额（含建议 CPC）展示按 ROUND_HALF_UP 两位（Q-031），对象字段保留全精度原值；
- 建议词不可获取时使用预设扩展词兜底并逐条标识「预设扩展词」，搜索量为空
  而非 0；无匹配供应商时返回空列表与说明，不编造报价。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Mapping

from finance.precision import money_result

#: 建议词离线样本数据来源。
SUGGESTION_DATA_SOURCE = "Amazon 搜索建议（离线样本）"
#: 预设扩展词兜底标识。
PRESET_KEYWORD_LABEL = "预设扩展词"
#: 供应商离线样本数据来源。
SUPPLIER_DATA_SOURCE = "1688 / Alibaba 离线样本"

DEFAULT_MAX_KEYWORDS = 20

#: 竞争度分档（FR-009 / Q-021）。
COMPETITION_HIGH = "high"
COMPETITION_MEDIUM = "medium"
COMPETITION_LOW = "low"
COMPETITION_UNKNOWN = "unknown"

CONFIDENCE_HIGH = "High"
CONFIDENCE_MEDIUM = "Medium"
CONFIDENCE_LOW = "Low"

#: 供应商平台与平台币种（FR-011 / Q-021）。
SUPPORTED_PLATFORMS = ("1688", "Alibaba")
PLATFORM_CURRENCIES: Mapping[str, str] = MappingProxyType(
    {"1688": "CNY", "Alibaba": "USD"}
)
SUPPORTED_CURRENCIES = ("CNY", "USD")

#: 跨币种比较模式。
COMPARISON_SINGLE_CURRENCY = "single_currency"
COMPARISON_UNIFIED_CURRENCY = "unified_currency"
COMPARISON_GROUPED_BY_CURRENCY = "grouped_by_currency"
COMPARISON_EMPTY = "empty"


class SourcingError(ValueError):
    """关键词研究与供应商寻源业务错误基类。"""


class SourcingInputError(SourcingError):
    """输入非法：种子词、最大关键词数、站点、目标区间、MOQ、平台或汇率不符合契约。"""


class SourcingDataError(SourcingError):
    """离线样本结构或取值非法：拒绝使用，不编造业务结果。"""


def _format_money(value: Decimal) -> str:
    """金额展示：ROUND_HALF_UP 两位（ADR-0002）。"""
    return money_result(value).display


def _format_decimal(value: Decimal) -> str:
    """非金额数值原样展示（去科学计数法，保留输入精度）。"""
    return format(value, "f")


def _format_rate(value: Decimal) -> str:
    """汇率展示：去尾零，不使用科学计数法。"""
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def _normalize_currency(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SourcingInputError(f"{label}无效：须为 CNY 或 USD")
    text = value.strip().upper()
    if text not in SUPPORTED_CURRENCIES:
        raise SourcingInputError(
            f"{label} {text} 暂不支持，仅支持 CNY 或 USD"
        )
    return text


# ---------------------------------------------------------------------------
# FR-009 关键词研究模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Keyword:
    """关键词研究单条结果（§14.1.1 关键词字段）。"""

    keyword: str
    search_volume: int | None
    competition_level: str
    suggested_cpc: Decimal | None
    is_long_tail: bool
    word_count: int | None
    data_label: str | None = None
    is_preset: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "keyword": self.keyword,
            "search_volume": self.search_volume,
            "competition_level": self.competition_level,
            "suggested_cpc": (
                None if self.suggested_cpc is None else _format_money(self.suggested_cpc)
            ),
            "is_long_tail": self.is_long_tail,
            "word_count": self.word_count,
            "data_label": self.data_label,
            "is_preset": self.is_preset,
        }


@dataclass(frozen=True)
class KeywordGroups:
    """关键词分组结果：核心词、长尾词、低竞争词（组间可重叠）。"""

    core: tuple[str, ...] = ()
    long_tail: tuple[str, ...] = ()
    low_competition: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, list[str]]:
        return {
            "core": list(self.core),
            "long_tail": list(self.long_tail),
            "low_competition": list(self.low_competition),
        }


@dataclass(frozen=True)
class KeywordResearchResult:
    """FR-009 关键词研究输出。"""

    seed_keyword: str
    site: str
    max_keywords: int
    keywords: tuple[Keyword, ...]
    groups: KeywordGroups
    data_source: str
    fallback_used: bool
    confidence: str
    total_before_truncation: int
    truncated: bool
    message: str
    notes: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        """是否返回了至少一个关键词；空结构按不可用处理。"""
        return bool(self.keywords)

    @property
    def empty(self) -> bool:
        return not self.available

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed_keyword": self.seed_keyword,
            "site": self.site,
            "max_keywords": self.max_keywords,
            "keywords": [item.to_dict() for item in self.keywords],
            "groups": self.groups.to_dict(),
            "data_source": self.data_source,
            "fallback_used": self.fallback_used,
            "confidence": self.confidence,
            "total_before_truncation": self.total_before_truncation,
            "truncated": self.truncated,
            "available": self.available,
            "empty": self.empty,
            "message": self.message,
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------------------
# FR-011 供应商寻源模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PriceRange:
    """目标/结果价格区间；输入须带币种（默认 USD），上下限含端点。

    构造时按 ADR-0002 入口精度解析上下限（拒绝浮点与布尔，60 位有效数字、
    数量级 ±1000），并校验下限不大于上限。
    """

    min: Any
    max: Any
    currency: Any = "USD"

    def __post_init__(self) -> None:
        from ._values import parse_money

        currency = _normalize_currency(self.currency, "价格区间币种")
        minimum = parse_money(
            self.min, "目标价格区间下限", SourcingInputError, non_negative=True
        )
        maximum = parse_money(
            self.max, "目标价格区间上限", SourcingInputError, non_negative=True
        )
        if minimum > maximum:
            raise SourcingInputError(
                f"目标价格区间下限 {minimum} 不能大于上限 {maximum}"
            )
        object.__setattr__(self, "min", minimum)
        object.__setattr__(self, "max", maximum)
        object.__setattr__(self, "currency", currency)

    @classmethod
    def _trusted(cls, minimum: Decimal, maximum: Decimal, currency: str) -> "PriceRange":
        """内部结果区间：已由计算得到，不重复施加 ADR-0002 入口限制。"""
        instance = object.__new__(cls)
        object.__setattr__(instance, "min", minimum)
        object.__setattr__(instance, "max", maximum)
        object.__setattr__(instance, "currency", currency)
        return instance

    def to_dict(self) -> dict[str, Any]:
        return {
            "min": _format_money(self.min),
            "max": _format_money(self.max),
            "currency": self.currency,
        }


@dataclass(frozen=True)
class ExchangeRate:
    """跨币种换算依据：方向固定为 1 base = rate quote（Q-144）。

    base 为报价币种、quote 为目标币种；rate 必须大于 0 并满足 ADR-0002 入口
    精度。缺来源或日期、日期非法时 usable 为 False，不参与折算（降级为按币种
    分组展示）。
    """

    base: Any
    quote: Any
    rate: Any
    source: Any = None
    as_of: Any = None

    def __post_init__(self) -> None:
        from ._values import parse_money

        base = _normalize_currency(self.base, "汇率基础币种")
        quote = _normalize_currency(self.quote, "汇率目标币种")
        if base == quote:
            raise SourcingInputError("汇率基础币种与目标币种不能相同")
        rate = parse_money(self.rate, "汇率", SourcingInputError, positive=True)
        raw_as_of = self.as_of
        if isinstance(raw_as_of, datetime):
            normalized_as_of = None
        elif isinstance(raw_as_of, date):
            normalized_as_of = raw_as_of.isoformat()
        elif isinstance(raw_as_of, str):
            normalized_as_of = raw_as_of.strip() or None
        else:
            normalized_as_of = None
        object.__setattr__(self, "base", base)
        object.__setattr__(self, "quote", quote)
        object.__setattr__(self, "rate", rate)
        object.__setattr__(self, "as_of", normalized_as_of)

    @property
    def value(self) -> Decimal:
        """归一后的汇率数值：1 base = value quote。"""
        return self.rate

    @property
    def unusable_reason(self) -> str | None:
        parts: list[str] = []
        if not isinstance(self.source, str) or not self.source.strip():
            parts.append("汇率来源缺失")
        if self.as_of is None:
            parts.append("汇率日期缺失")
        else:
            try:
                date.fromisoformat(self.as_of)
            except (ValueError, TypeError):
                parts.append("汇率日期无效")
        return "、".join(parts) if parts else None

    @property
    def invalid_reason(self) -> str | None:
        """unusable_reason 的别名。"""
        return self.unusable_reason

    @property
    def usable(self) -> bool:
        return self.unusable_reason is None

    @property
    def direction(self) -> str:
        return f"1 {self.base} = {_format_rate(self.rate)} {self.quote}"


@dataclass(frozen=True)
class ExchangeRateInfo:
    """结果中标注的已采用汇率元数据（含来源与日期）。"""

    base: str
    quote: str
    rate: Decimal
    source: str
    as_of: str
    direction: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "base": self.base,
            "quote": self.quote,
            "rate": _format_rate(self.rate),
            "source": self.source,
            "as_of": self.as_of,
            "direction": self.direction,
        }


@dataclass(frozen=True)
class Supplier:
    """单个供应商报价（§14.1.1 供应商字段 + 可比性所需规格/单位/币种）。"""

    supplier_id: str | None
    name: str
    platform: str
    currency: str
    price: Decimal
    min_order_qty: int
    spec: str
    unit: str
    store_rating: Decimal
    total_revenue: Decimal
    contact_info: str
    product_url: str
    min_order_amount: Decimal | None = None
    converted_price: Decimal | None = None
    converted_currency: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "supplier_id": self.supplier_id,
            "name": self.name,
            "platform": self.platform,
            "currency": self.currency,
            "price": _format_money(self.price),
            "min_order_qty": self.min_order_qty,
            "spec": self.spec,
            "unit": self.unit,
            "store_rating": _format_decimal(self.store_rating),
            "total_revenue": _format_money(self.total_revenue),
            "contact_info": self.contact_info,
            "product_url": self.product_url,
            "min_order_amount": (
                None
                if self.min_order_amount is None
                else _format_money(self.min_order_amount)
            ),
            "converted_price": (
                None
                if self.converted_price is None
                else _format_money(self.converted_price)
            ),
            "converted_currency": self.converted_currency,
        }


@dataclass(frozen=True)
class CurrencyGroup:
    """同一币种下的供应商分组与组内价格区间。"""

    currency: str
    suppliers: tuple[Supplier, ...]
    price_range: PriceRange

    def to_dict(self) -> dict[str, Any]:
        return {
            "currency": self.currency,
            "suppliers": [item.to_dict() for item in self.suppliers],
            "price_range": self.price_range.to_dict(),
        }


@dataclass(frozen=True)
class SupplierSourcingResult:
    """FR-011 供应商寻源输出。

    跨币种不可折算（comparison_mode="grouped_by_currency"）时，suppliers 为
    按币种分组后的平铺列表，仅用于遍历，不构成跨币种排序；跨币种比较以
    groups 为准，且 price_range 为 None、cross_currency_ranking 为 False。
    """

    product_name: str
    platform: str | None
    suppliers: tuple[Supplier, ...]
    groups: tuple[CurrencyGroup, ...]
    price_range: PriceRange | None
    comparison_mode: str
    unified_currency: str | None
    exchange_rate: ExchangeRateInfo | None
    confidence: str
    message: str
    notes: tuple[str, ...] = ()
    data_source: str = SUPPLIER_DATA_SOURCE

    @property
    def available(self) -> bool:
        return bool(self.suppliers)

    @property
    def empty(self) -> bool:
        return not self.available

    @property
    def cross_currency_ranking(self) -> bool:
        """是否给出了跨币种的统一排序；按币种分组时为 False。"""
        return bool(self.suppliers) and self.comparison_mode in {
            COMPARISON_SINGLE_CURRENCY,
            COMPARISON_UNIFIED_CURRENCY,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "product_name": self.product_name,
            "platform": self.platform,
            "suppliers": [item.to_dict() for item in self.suppliers],
            "groups": [group.to_dict() for group in self.groups],
            "price_range": (
                None if self.price_range is None else self.price_range.to_dict()
            ),
            "comparison_mode": self.comparison_mode,
            "unified_currency": self.unified_currency,
            "cross_currency_ranking": self.cross_currency_ranking,
            "exchange_rate": (
                None if self.exchange_rate is None else self.exchange_rate.to_dict()
            ),
            "confidence": self.confidence,
            "available": self.available,
            "empty": self.empty,
            "message": self.message,
            "notes": list(self.notes),
            "data_source": self.data_source,
        }


__all__ = [
    "COMPARISON_EMPTY",
    "COMPARISON_GROUPED_BY_CURRENCY",
    "COMPARISON_SINGLE_CURRENCY",
    "COMPARISON_UNIFIED_CURRENCY",
    "COMPETITION_HIGH",
    "COMPETITION_LOW",
    "COMPETITION_MEDIUM",
    "COMPETITION_UNKNOWN",
    "CONFIDENCE_HIGH",
    "CONFIDENCE_LOW",
    "CONFIDENCE_MEDIUM",
    "DEFAULT_MAX_KEYWORDS",
    "CurrencyGroup",
    "ExchangeRate",
    "ExchangeRateInfo",
    "Keyword",
    "KeywordGroups",
    "KeywordResearchResult",
    "PLATFORM_CURRENCIES",
    "PRESET_KEYWORD_LABEL",
    "PriceRange",
    "SUGGESTION_DATA_SOURCE",
    "SUPPLIER_DATA_SOURCE",
    "SUPPORTED_CURRENCIES",
    "SUPPORTED_PLATFORMS",
    "SourcingDataError",
    "SourcingError",
    "SourcingInputError",
    "Supplier",
    "SupplierSourcingResult",
]
