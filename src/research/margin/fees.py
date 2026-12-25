"""FBA 费率表校验与查表（FR-010 / Q-020）。

费率表由调用方（财务口径）提供，每条须带站点、类目、尺寸档与生效期标记；
模块不内置任何费率数值，缺适用条目时不编造 FBA 费用。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import re

from ._values import optional_text, parse_decimal, require_text
from .models import SIZE_TIERS, InvalidMarginInput

_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TABLE_CURRENCY = "USD"


def parse_iso_date(value: object, label: str) -> str:
    """解析 YYYY-MM-DD 日期文本或 date 对象，返回规范 ISO 文本。"""
    if isinstance(value, datetime):
        raise InvalidMarginInput(f"{label}无效：须为 YYYY-MM-DD 日期，不接受日期时间")
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise InvalidMarginInput(f"{label}无效：须为 YYYY-MM-DD 日期文本")
    text = value.strip()
    if not _DATE_PATTERN.match(text):
        raise InvalidMarginInput(f"{label}无效：须为 YYYY-MM-DD 日期文本")
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise InvalidMarginInput(f"{label}无效：不是有效日历日期") from exc
    if parsed.isoformat() != text:
        raise InvalidMarginInput(f"{label}无效：须为 YYYY-MM-DD 日期文本")
    return text


@dataclass(frozen=True)
class FbaFeeEntry:
    """单条 FBA 费率：站点、类目、尺寸档、生效期（含两端）与配送费。"""

    site: object
    category: object
    size_tier: object
    effective_from: object
    effective_to: object
    fulfillment_fee: object
    currency: object = _TABLE_CURRENCY

    def __post_init__(self) -> None:
        site = require_text(self.site, "费率表站点").upper()
        category = require_text(self.category, "费率表类目")
        size_tier = require_text(self.size_tier, "费率表尺寸档")
        if size_tier not in SIZE_TIERS:
            raise InvalidMarginInput(
                f"费率表尺寸档无效：仅支持 {' / '.join(SIZE_TIERS)}，实际 {size_tier}"
            )
        currency = require_text(self.currency, "费率表币种").upper()
        if currency != _TABLE_CURRENCY:
            raise InvalidMarginInput("费率表币种无效：首版仅支持 USD")
        start = parse_iso_date(self.effective_from, "费率表生效起始日")
        end = parse_iso_date(self.effective_to, "费率表生效截止日")
        if end < start:
            raise InvalidMarginInput("费率表生效期无效：截止日不能早于起始日")
        fee = parse_decimal(self.fulfillment_fee, "FBA 配送费")
        if fee < 0:
            raise InvalidMarginInput("FBA 配送费无效：不能为负")
        object.__setattr__(self, "site", site)
        object.__setattr__(self, "category", category)
        object.__setattr__(self, "size_tier", size_tier)
        object.__setattr__(self, "currency", currency)
        object.__setattr__(self, "effective_from", start)
        object.__setattr__(self, "effective_to", end)
        object.__setattr__(self, "fulfillment_fee", fee)


@dataclass(frozen=True)
class FbaFeeTable:
    """带版本、站点、类目、尺寸档与生效期标记的 FBA 费率表；不可变。"""

    version: object
    entries: object
    source: object = None

    def __post_init__(self) -> None:
        version = require_text(self.version, "费率表版本")
        source = optional_text(self.source, "费率表来源")
        raw = self.entries
        if isinstance(raw, (str, bytes, FbaFeeEntry)):
            raise InvalidMarginInput("费率表条目无效：须为 FbaFeeEntry 的集合")
        try:
            items = tuple(raw)
        except TypeError as exc:
            raise InvalidMarginInput("费率表条目无效：须为 FbaFeeEntry 的集合") from exc
        if not items:
            raise InvalidMarginInput("费率表无效：至少需要一条费率条目")
        for item in items:
            if not isinstance(item, FbaFeeEntry):
                raise InvalidMarginInput("费率表条目无效：须为 FbaFeeEntry")
        for index, first in enumerate(items):
            for second in items[index + 1 :]:
                if (
                    first.site,
                    first.category,
                    first.size_tier,
                ) != (second.site, second.category, second.size_tier):
                    continue
                if (
                    first.effective_from <= second.effective_to
                    and second.effective_from <= first.effective_to
                ):
                    raise InvalidMarginInput(
                        "费率表存在重叠条目："
                        f"{first.site} / {first.category} / {first.size_tier} "
                        f"（{first.effective_from}~{first.effective_to} 与 "
                        f"{second.effective_from}~{second.effective_to}）"
                    )
        object.__setattr__(self, "version", version)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "entries", items)


def find_fee_entry(
    table: FbaFeeTable,
    *,
    site: str,
    category: str,
    size_tier: str,
    effective_on: str,
) -> FbaFeeEntry | None:
    """按站点、类目、尺寸档与生效日（含两端）查找唯一适用条目。"""
    for entry in table.entries:
        if (
            entry.site == site
            and entry.category == category
            and entry.size_tier == size_tier
            and entry.effective_from <= effective_on <= entry.effective_to
        ):
            return entry
    return None


__all__ = ["FbaFeeEntry", "FbaFeeTable", "find_fee_entry", "parse_iso_date"]
