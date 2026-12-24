"""T-205 / FR-011 供应商寻源：平台、价格区间、MOQ 与跨币种比较（ACC-120、121）。

口径：
- 支持 1688（CNY）与 Alibaba（USD），首版仅使用获准离线样本（Q-016）；
- 输入产品名、目标价格区间（须带币种）、最小起订量（本次采购数量）与可选
  平台；区间与 MOQ 含端点（Q-142）；缺省不限制；
- 同币种按原报价升序排列，输出价格区间最小与最大值；
- 跨币种保留原报价：仅当全部匹配报价同规格、同计价单位且提供可追溯汇率
  （正汇率、方向 1 base = rate quote、来源与 ISO 日期，Q-144）时折成目标
  币种（quote）统一排序并标注汇率来源；否则按币种分组、各组内升序，不给出
  跨币种排序，价格区间仅在组内给出；
- 目标价格区间为带币种区间：同币种直接比较；跨币种可换算时折算后比较；
  无法换算（无可追溯汇率）时保留该报价并说明，不因缺换汇依据剔除或混排；
- 汇率留痕：只要汇率实际参与了目标价格区间筛选（跨币种折算比较），无论结果
  落在单币种、统一排序还是按币种分组分支，均保留 ExchangeRateInfo（来源、
  日期、方向）并在说明中注明；未使用汇率的路径 exchange_rate 保持 None；
- 无匹配供应商或样本不可读时返回空列表、Low 置信度与说明，不编造报价；
- 入口遵循 ADR-0002：报价与汇率拒绝浮点与布尔，60 位有效数字、数量级
  ±1000；整数报价按原值解释；
- 只读、确定性，可安全并发调用；离线样本结构或字段非法时抛出数据错误。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from finance.precision import fraction_decimal

from ._values import (
    parse_money,
    parse_positive_int,
    require_text,
)
from .catalog import SUPPLIERS_FILE, load_json_mapping, resolve_data_path
from .models import (
    COMPARISON_EMPTY,
    COMPARISON_GROUPED_BY_CURRENCY,
    COMPARISON_SINGLE_CURRENCY,
    COMPARISON_UNIFIED_CURRENCY,
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    PLATFORM_CURRENCIES,
    SUPPLIER_DATA_SOURCE,
    CurrencyGroup,
    ExchangeRate,
    ExchangeRateInfo,
    PriceRange,
    SourcingDataError,
    SourcingInputError,
    Supplier,
    SupplierSourcingResult,
)

_MISSING = object()


@dataclass(frozen=True)
class _Quote:
    """解析后的单条离线报价（内部使用）。"""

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
    min_order_amount: Decimal | None


def _lookup_product(products: Mapping[Any, Any], product_name: str) -> object:
    target = product_name.strip().casefold()
    for key, value in products.items():
        if isinstance(key, str) and key.strip().casefold() == target:
            return value
    return _MISSING


def _normalize_platform_input(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise SourcingInputError("平台无效：须为 1688 或 Alibaba")
    folded = value.strip().casefold()
    for platform in PLATFORM_CURRENCIES:
        if platform.casefold() == folded:
            return platform
    raise SourcingInputError(
        f"平台 {value.strip()} 不受支持，仅支持 1688 或 Alibaba"
    )


def _normalize_record_platform(value: object, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SourcingDataError(f"{context}的 platform 必须为非空文本")
    folded = value.strip().casefold()
    for platform in PLATFORM_CURRENCIES:
        if platform.casefold() == folded:
            return platform
    raise SourcingDataError(
        f"{context}的 platform {value.strip()} 不受支持，仅支持 1688 或 Alibaba"
    )


def _parse_record(raw: object, index: int) -> _Quote:
    context = f"第 {index} 条供应商记录"
    if not isinstance(raw, Mapping):
        raise SourcingDataError(f"{context}必须为对象")
    platform = _normalize_record_platform(raw.get("platform"), context)
    expected_currency = PLATFORM_CURRENCIES[platform]
    raw_currency = raw.get("currency")
    if not isinstance(raw_currency, str) or not raw_currency.strip():
        raise SourcingDataError(
            f"{context}的 currency 必须为 {expected_currency}"
        )
    currency = raw_currency.strip().upper()
    if currency != expected_currency:
        raise SourcingDataError(
            f"{context}的 currency 为 {currency}，与平台 {platform} 要求的"
            f" {expected_currency} 不一致"
        )

    raw_supplier_id = raw.get("supplier_id")
    if raw_supplier_id is None:
        supplier_id: str | None = None
    else:
        supplier_id = require_text(
            raw_supplier_id, f"{context}的 supplier_id", SourcingDataError
        )

    name = require_text(raw.get("name"), f"{context}的 name", SourcingDataError)
    price = parse_money(
        raw.get("price"), f"{context}的 price", SourcingDataError, positive=True
    )
    min_order_qty = parse_positive_int(
        raw.get("min_order_qty"),
        f"{context}的 min_order_qty",
        SourcingDataError,
    )
    spec = require_text(raw.get("spec"), f"{context}的 spec", SourcingDataError)
    unit = require_text(raw.get("unit"), f"{context}的 unit", SourcingDataError)
    store_rating = parse_money(
        raw.get("store_rating"),
        f"{context}的 store_rating",
        SourcingDataError,
        non_negative=True,
    )
    total_revenue = parse_money(
        raw.get("total_revenue"),
        f"{context}的 total_revenue",
        SourcingDataError,
        non_negative=True,
    )
    contact_info = require_text(
        raw.get("contact_info"), f"{context}的 contact_info", SourcingDataError
    )
    product_url = require_text(
        raw.get("product_url"), f"{context}的 product_url", SourcingDataError
    )
    raw_min_amount = raw.get("min_order_amount")
    if raw_min_amount is None:
        min_order_amount: Decimal | None = None
    else:
        min_order_amount = parse_money(
            raw_min_amount,
            f"{context}的 min_order_amount",
            SourcingDataError,
            non_negative=True,
        )

    return _Quote(
        supplier_id=supplier_id,
        name=name,
        platform=platform,
        currency=currency,
        price=price,
        min_order_qty=min_order_qty,
        spec=spec,
        unit=unit,
        store_rating=store_rating,
        total_revenue=total_revenue,
        contact_info=contact_info,
        product_url=product_url,
        min_order_amount=min_order_amount,
    )


def _load_product_quotes(
    path: Path, product_name: str
) -> tuple[tuple[_Quote, ...] | None, str | None]:
    data = load_json_mapping(path)
    if data is None:
        return None, "供应商离线样本文件缺失或无法读取"
    products = data.get("products")
    if not isinstance(products, Mapping):
        raise SourcingDataError("供应商离线样本的 products 必须为对象")
    raw_records = _lookup_product(products, product_name)
    if raw_records is _MISSING:
        return None, f"未找到产品「{product_name}」的离线供应商样本"
    if not isinstance(raw_records, list):
        raise SourcingDataError("供应商离线样本的产品条目必须为数组")
    parsed = tuple(
        _parse_record(raw, index) for index, raw in enumerate(raw_records, start=1)
    )
    if not parsed:
        return None, f"产品「{product_name}」的离线供应商样本为空"
    return parsed, None


def _to_supplier(
    quote: _Quote,
    *,
    converted_price: Decimal | None = None,
    converted_currency: str | None = None,
) -> Supplier:
    return Supplier(
        supplier_id=quote.supplier_id,
        name=quote.name,
        platform=quote.platform,
        currency=quote.currency,
        price=quote.price,
        min_order_qty=quote.min_order_qty,
        spec=quote.spec,
        unit=quote.unit,
        store_rating=quote.store_rating,
        total_revenue=quote.total_revenue,
        contact_info=quote.contact_info,
        product_url=quote.product_url,
        min_order_amount=quote.min_order_amount,
        converted_price=converted_price,
        converted_currency=converted_currency,
    )


def _convert_amount(
    amount: Decimal,
    from_currency: str,
    to_currency: str,
    rate: ExchangeRate | None,
) -> tuple[Fraction | None, str | None]:
    """把金额换算到目标币种；缺可追溯依据或方向不匹配时返回 (None, 原因)。"""
    if from_currency == to_currency:
        return Fraction(amount), None
    if rate is None:
        return None, "未提供可追溯汇率"
    if not rate.usable:
        return None, rate.unusable_reason or "汇率不可追溯"
    if from_currency == rate.base and to_currency == rate.quote:
        return Fraction(amount) * Fraction(rate.value), None
    if from_currency == rate.quote and to_currency == rate.base:
        return Fraction(amount) / Fraction(rate.value), None
    return (
        None,
        f"报价币种 {from_currency} 不在汇率 {rate.base}→{rate.quote} 的可换算范围内",
    )


def _exchange_rate_info(rate: ExchangeRate) -> ExchangeRateInfo:
    """把可用汇率转为结果中的汇率留痕元数据（来源、日期、方向）。"""
    return ExchangeRateInfo(
        base=rate.base,
        quote=rate.quote,
        rate=rate.value,
        source=rate.source.strip(),
        as_of=rate.as_of,
        direction=rate.direction,
    )


def _filter_rate_note(rate: ExchangeRate, target_currency: str) -> str:
    """汇率实际参与目标价格区间筛选时的说明文本。"""
    info = _exchange_rate_info(rate)
    return (
        f"已按汇率 {info.direction} 将报价折算为 {target_currency} 后筛选目标价格区间；"
        f"汇率来源：{info.source}，日期：{info.as_of}"
    )


def _filter_quotes(
    quotes: tuple[_Quote, ...],
    *,
    platform: str | None,
    moq: int | None,
    price_range: PriceRange | None,
    rate: ExchangeRate | None,
    notes: list[str],
) -> tuple[tuple[_Quote, ...], bool]:
    """按平台、MOQ 与目标价格区间筛选；返回 (匹配报价, 汇率是否实际参与筛选)。"""
    filtered: list[_Quote] = []
    unfiltered_currencies: set[str] = set()
    fx_applied = False
    for quote in quotes:
        if platform is not None and quote.platform != platform:
            continue
        if moq is not None and quote.min_order_qty > moq:
            continue
        if price_range is not None:
            if quote.currency == price_range.currency:
                if not (price_range.min <= quote.price <= price_range.max):
                    continue
            else:
                converted, _ = _convert_amount(
                    quote.price, quote.currency, price_range.currency, rate
                )
                if converted is None:
                    # 无法与目标区间比较：保留原报价并说明，不因缺换汇依据剔除或混排。
                    unfiltered_currencies.add(quote.currency)
                else:
                    # 不同币种换算成功必然实际使用了可追溯汇率。
                    fx_applied = True
                    if not (
                        Fraction(price_range.min)
                        <= converted
                        <= Fraction(price_range.max)
                    ):
                        continue
        filtered.append(quote)
    if price_range is not None and unfiltered_currencies:
        for currency in sorted(unfiltered_currencies):
            notes.append(
                f"{currency} 报价因缺少可追溯汇率，无法换算为 "
                f"{price_range.currency}，未按目标价格区间过滤，已保留原报价"
            )
    return tuple(filtered), fx_applied


def _unified_block_reason(
    quotes: tuple[_Quote, ...], rate: ExchangeRate | None
) -> str | None:
    """跨币种统一排序条件不满足时返回说明；满足返回 None。"""
    pairs = {
        (quote.spec.strip().casefold(), quote.unit.strip().casefold())
        for quote in quotes
    }
    if len(pairs) > 1:
        return "报价规格或计价单位不一致，无法统一折算排序，按币种分组展示"
    if rate is None:
        return "未提供可追溯汇率，跨币种报价按币种分组展示，不给出跨币种排序"
    if not rate.usable:
        return (
            f"汇率不可追溯（{rate.unusable_reason}），跨币种报价按币种分组展示，"
            "不给出跨币种排序"
        )
    currencies = {quote.currency for quote in quotes}
    if not currencies <= {rate.base, rate.quote}:
        return (
            f"报价币种不在汇率 {rate.base}→{rate.quote} 的可换算范围内，"
            "按币种分组展示"
        )
    return None


def _empty_result(
    product_name: str, platform: str | None, message: str, notes: list[str]
) -> SupplierSourcingResult:
    return SupplierSourcingResult(
        product_name=product_name,
        platform=platform,
        suppliers=(),
        groups=(),
        price_range=None,
        comparison_mode=COMPARISON_EMPTY,
        unified_currency=None,
        exchange_rate=None,
        confidence=CONFIDENCE_LOW,
        message=message,
        notes=tuple(notes),
        data_source=SUPPLIER_DATA_SOURCE,
    )


def source_suppliers(
    product_name: object,
    price_range: PriceRange | None = None,
    moq: object = None,
    platform: object = None,
    *,
    suppliers_path: str | Path | None = None,
    exchange_rate: ExchangeRate | None = None,
) -> SupplierSourcingResult:
    """按产品名、目标价格区间、MOQ 与平台匹配供应商；只读、确定性、可并发调用。"""
    if not isinstance(product_name, str) or not product_name.strip():
        raise SourcingInputError("产品名称无效：须为非空文本")
    normalized_product = product_name.strip()

    normalized_platform = _normalize_platform_input(platform)

    if moq is None:
        normalized_moq: int | None = None
    else:
        normalized_moq = parse_positive_int(moq, "最小起订量", SourcingInputError)

    if price_range is not None and not isinstance(price_range, PriceRange):
        raise SourcingInputError("目标价格区间须为 PriceRange（含币种）")
    if exchange_rate is not None and not isinstance(exchange_rate, ExchangeRate):
        raise SourcingInputError("汇率须为 ExchangeRate")

    notes: list[str] = []
    path = resolve_data_path(SUPPLIERS_FILE, suppliers_path)
    quotes, unavailable_reason = _load_product_quotes(path, normalized_product)
    if quotes is None:
        reason = unavailable_reason or "无匹配供应商"
        message = f"{reason}，无匹配供应商，未编造报价"
        return _empty_result(normalized_product, normalized_platform, message, [reason])

    matched, fx_applied = _filter_quotes(
        quotes,
        platform=normalized_platform,
        moq=normalized_moq,
        price_range=price_range,
        rate=exchange_rate,
        notes=notes,
    )
    if not matched:
        message = "没有符合条件（平台、目标价格区间与 MOQ）的供应商，无匹配供应商，未编造报价"
        notes.append(message)
        return _empty_result(normalized_product, normalized_platform, message, notes)

    currencies = sorted({quote.currency for quote in matched})

    # 同币种：直接按原报价升序排列。
    if len(currencies) == 1:
        currency = currencies[0]
        indexed = sorted(
            enumerate(matched), key=lambda item: (item[1].price, item[0])
        )
        suppliers = tuple(_to_supplier(quote) for _, quote in indexed)
        price_range_result = PriceRange._trusted(
            minimum=suppliers[0].price,
            maximum=suppliers[-1].price,
            currency=currency,
        )
        group = CurrencyGroup(
            currency=currency,
            suppliers=suppliers,
            price_range=price_range_result,
        )
        single_fx_info: ExchangeRateInfo | None = None
        if fx_applied and exchange_rate is not None and exchange_rate.usable:
            # 汇率实际参与了目标价格区间筛选：按 ADR-0002 保留来源、日期与方向。
            single_fx_info = _exchange_rate_info(exchange_rate)
            assert price_range is not None
            notes.append(_filter_rate_note(exchange_rate, price_range.currency))
        return SupplierSourcingResult(
            product_name=normalized_product,
            platform=normalized_platform,
            suppliers=suppliers,
            groups=(group,),
            price_range=price_range_result,
            comparison_mode=COMPARISON_SINGLE_CURRENCY,
            unified_currency=currency,
            exchange_rate=single_fx_info,
            confidence=CONFIDENCE_HIGH,
            message=f"共匹配 {len(suppliers)} 条 {currency} 供应商报价，按价格升序排列",
            notes=tuple(notes),
            data_source=SUPPLIER_DATA_SOURCE,
        )

    # 跨币种：同规格同单位且有可追溯汇率时折算统一排序。
    block_reason = _unified_block_reason(matched, exchange_rate)
    if block_reason is None:
        assert exchange_rate is not None
        converted: list[tuple[Fraction, int, _Quote]] = []
        for index, quote in enumerate(matched):
            value, _ = _convert_amount(
                quote.price, quote.currency, exchange_rate.quote, exchange_rate
            )
            assert value is not None
            converted.append((value, index, quote))
        converted.sort(key=lambda item: (item[0], item[1]))
        suppliers = tuple(
            _to_supplier(
                quote,
                converted_price=fraction_decimal(value),
                converted_currency=exchange_rate.quote,
            )
            for value, _, quote in converted
        )
        minimum = fraction_decimal(converted[0][0])
        maximum = fraction_decimal(converted[-1][0])
        price_range_result = PriceRange._trusted(
            minimum=minimum,
            maximum=maximum,
            currency=exchange_rate.quote,
        )
        group = CurrencyGroup(
            currency=exchange_rate.quote,
            suppliers=suppliers,
            price_range=price_range_result,
        )
        fx_info = _exchange_rate_info(exchange_rate)
        fx_note = (
            f"已按汇率 {exchange_rate.direction} 折算为 {exchange_rate.quote} "
            f"统一排序；汇率来源：{fx_info.source}，日期：{fx_info.as_of}"
        )
        return SupplierSourcingResult(
            product_name=normalized_product,
            platform=normalized_platform,
            suppliers=suppliers,
            groups=(group,),
            price_range=price_range_result,
            comparison_mode=COMPARISON_UNIFIED_CURRENCY,
            unified_currency=exchange_rate.quote,
            exchange_rate=fx_info,
            confidence=CONFIDENCE_HIGH,
            message=(
                f"共匹配 {len(suppliers)} 条供应商报价，已按折算后的 "
                f"{exchange_rate.quote} 报价升序排列"
            ),
            notes=tuple(notes) + (fx_note,),
            data_source=SUPPLIER_DATA_SOURCE,
        )

    # 跨币种且不可统一折算：按币种分组、各自升序，不给出跨币种排序。
    notes.append(block_reason)
    group_fx_info: ExchangeRateInfo | None = None
    if fx_applied and exchange_rate is not None and exchange_rate.usable:
        # 汇率未用于统一排序但参与了目标价格区间筛选：保留汇率来源、日期与方向。
        group_fx_info = _exchange_rate_info(exchange_rate)
        assert price_range is not None
        notes.append(_filter_rate_note(exchange_rate, price_range.currency))
    group_list: list[CurrencyGroup] = []
    flat: list[Supplier] = []
    for currency in currencies:
        indexed = sorted(
            (
                (index, quote)
                for index, quote in enumerate(matched)
                if quote.currency == currency
            ),
            key=lambda item: (item[1].price, item[0]),
        )
        group_suppliers = tuple(_to_supplier(quote) for _, quote in indexed)
        group_range = PriceRange._trusted(
            minimum=group_suppliers[0].price,
            maximum=group_suppliers[-1].price,
            currency=currency,
        )
        group_list.append(
            CurrencyGroup(
                currency=currency,
                suppliers=group_suppliers,
                price_range=group_range,
            )
        )
        flat.extend(group_suppliers)
    return SupplierSourcingResult(
        product_name=normalized_product,
        platform=normalized_platform,
        suppliers=tuple(flat),
        groups=tuple(group_list),
        price_range=None,
        comparison_mode=COMPARISON_GROUPED_BY_CURRENCY,
        unified_currency=None,
        exchange_rate=group_fx_info,
        confidence=CONFIDENCE_MEDIUM,
        message=(
            f"共匹配 {len(flat)} 条供应商报价；跨币种报价按币种分组展示，"
            "不给出跨币种排序"
        ),
        notes=tuple(notes),
        data_source=SUPPLIER_DATA_SOURCE,
    )


__all__ = [
    "source_suppliers",
]
