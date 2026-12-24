"""T-207 / FR-012 V1.0 离线分段表：五维原始指标到 0～100 单维得分。

分段表独立配置为 selection_score_v1.0，阈值为离线经验参数，不接受模型修改。
各表按书写顺序取首个匹配项；先验证输入，再以未展示舍入值精确比较。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from decimal import Decimal
from fractions import Fraction

from ._values import (
    is_missing,
    optional_text,
    parse_decimal,
    require_text,
    to_decimal,
)
from .models import (
    DIMENSION_LABELS,
    WEIGHTS,
    CompetitorListing,
    DemandObservation,
    DimensionScore,
    InvalidScoreInput,
    ProfitInput,
    SupplierQuote,
    SupplyRequirement,
    SupplySearchResult,
    TrendPoint,
    TrendSeries,
)

_ZERO = Decimal("0")


def _missing(
    dimension: str,
    reason: str,
    details: tuple[tuple[str, object], ...] = (),
) -> DimensionScore:
    return DimensionScore(
        dimension=dimension,
        label=DIMENSION_LABELS[dimension],
        weight=WEIGHTS[dimension],
        raw_value=None,
        score=None,
        missing_reason=reason,
        details=details,
    )


def _result(
    dimension: str,
    raw_value: Decimal,
    score: Decimal,
    details: tuple[tuple[str, object], ...] = (),
) -> DimensionScore:
    return DimensionScore(
        dimension=dimension,
        label=DIMENSION_LABELS[dimension],
        weight=WEIGHTS[dimension],
        raw_value=raw_value,
        score=score,
        missing_reason=None,
        details=details,
    )


# ---------------------------------------------------------------------------
# 需求维度：同站点、同关键词按 ASIN 去重，取预估月销量中位数（FR-007）
# ---------------------------------------------------------------------------

_DEMAND_THRESHOLDS: tuple[tuple[Decimal, Decimal], ...] = (
    (Decimal("3000"), Decimal("100")),
    (Decimal("1500"), Decimal("90")),
    (Decimal("800"), Decimal("80")),
    (Decimal("500"), Decimal("70")),
    (Decimal("300"), Decimal("60")),
    (Decimal("100"), Decimal("40")),
    (Decimal("50"), Decimal("20")),
)

_MONTHLY_PERIODS = frozenset({"month", "monthly", "per_month", "月", "件/月"})


def _scope_filter(value: object, label: str, *, fold: bool) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise InvalidScoreInput(f"{label}筛选条件无效：须为非空文本或 None")
    text = value.strip()
    return text.casefold() if fold else text.upper()


def score_demand(
    observations: Iterable[DemandObservation] | None,
    *,
    keyword: str | None = None,
    site: str | None = None,
) -> DimensionScore:
    """按 selection_score_v1.0 计算市场需求得分。

    剔除缺失、负数、周期不明项，ERP 自有销量只作核对；去重后有效竞品
    至少 5 个，否则缺分说明。按书写顺序取首个命中的下限（含端点）。
    """
    if observations is None:
        return _missing("demand", "市场需求数据缺失，不出市场需求分")
    if isinstance(observations, (str, bytes, bytearray)) or not isinstance(
        observations, Iterable
    ):
        raise InvalidScoreInput("市场需求输入无效：须为竞品销量观测序列")
    keyword_filter = _scope_filter(keyword, "关键词", fold=True)
    site_filter = _scope_filter(site, "站点", fold=False)

    selected: dict[str, Decimal] = {}
    duplicates = 0
    erp_ignored = 0
    filtered = 0

    for observation in observations:
        if not isinstance(observation, DemandObservation):
            raise InvalidScoreInput("市场需求输入无效：观测项须为 DemandObservation")

        source = optional_text(observation.source, "销量来源") or "market"
        if source.casefold() == "erp":
            erp_ignored += 1
            continue

        if keyword_filter is not None:
            obs_keyword = optional_text(observation.keyword, "关键词") or ""
            if obs_keyword.casefold() != keyword_filter:
                filtered += 1
                continue
        if site_filter is not None:
            obs_site = optional_text(observation.site, "站点") or ""
            if obs_site.upper() != site_filter:
                filtered += 1
                continue

        asin_text = optional_text(observation.asin, "ASIN")
        if asin_text is None:
            filtered += 1
            continue
        asin_key = asin_text.casefold()

        period = observation.period
        if not isinstance(period, str) or period.strip().casefold() not in _MONTHLY_PERIODS:
            filtered += 1
            continue

        raw_sales = observation.estimated_monthly_sales
        if is_missing(raw_sales):
            filtered += 1
            continue
        sales = parse_decimal(raw_sales, "预估月销量")
        if sales < _ZERO:
            filtered += 1
            continue

        if asin_key in selected:
            duplicates += 1
            continue
        selected[asin_key] = sales

    sample_size = len(selected)
    details = (
        ("estimated", True),
        ("unit", "件"),
        ("sample_size", sample_size),
        ("duplicates_ignored", duplicates),
        ("erp_ignored", erp_ignored),
        ("filtered_ignored", filtered),
    )
    if sample_size < 5:
        return _missing(
            "demand",
            f"有效竞品至少 5 个，去重清洗后仅 {sample_size} 个，不出市场需求分",
            details,
        )

    values = sorted(selected.values())
    middle = sample_size // 2
    if sample_size % 2:
        median_fraction = Fraction(values[middle])
    else:
        median_fraction = (
            Fraction(values[middle - 1]) + Fraction(values[middle])
        ) / 2
    median = to_decimal(median_fraction)

    score = _ZERO
    for threshold, points in _DEMAND_THRESHOLDS:
        if median_fraction >= Fraction(threshold):
            score = points
            break
    return _result("demand", median, score, details)


# ---------------------------------------------------------------------------
# 趋势维度：最近 24 个完整自然月，后 12 月均值 / 前 12 月均值
# ---------------------------------------------------------------------------

_MONTH_PATTERN = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def _month_index(value: object) -> int:
    if not isinstance(value, str):
        raise InvalidScoreInput("趋势月份无效：须为 YYYY-MM 文本")
    matched = _MONTH_PATTERN.fullmatch(value.strip())
    if not matched:
        raise InvalidScoreInput(f"趋势月份无效：{value!r} 须为 YYYY-MM")
    year, month = int(matched.group(1)), int(matched.group(2))
    return year * 12 + (month - 1)


def score_trend(series: TrendSeries | None) -> DimensionScore:
    """按 selection_score_v1.0 计算趋势得分。

    默认最近 24 个连续完整自然月；前 12 月均值为零、序列不足、来源不可用
    或 FR-005 的 stable + Low 回退均缺分，不作为有效观测。
    """
    if series is None:
        return _missing("trend", "趋势数据缺失，不出趋势分")
    if not isinstance(series, TrendSeries):
        raise InvalidScoreInput("趋势输入无效：须为 TrendSeries")
    if not isinstance(series.points, (tuple, list)):
        raise InvalidScoreInput("趋势输入无效：points 须为观测序列")
    if not isinstance(series.available, bool) or not isinstance(series.fallback, bool):
        raise InvalidScoreInput("趋势输入无效：available 与 fallback 须为布尔值")

    reason = series.reason or "趋势来源不可用（stable + Low 回退不可作为有效观测）"
    if series.available is False:
        return _missing("trend", reason)
    if series.fallback is True:
        return _missing(
            "trend",
            "趋势来源为 stable + Low 回退，不可作为有效观测",
        )
    confidence = optional_text(series.confidence, "趋势置信度")
    direction = optional_text(series.direction, "趋势方向")
    if (
        confidence is not None
        and confidence.casefold() == "low"
        and direction is not None
        and direction.casefold() == "stable"
    ):
        return _missing(
            "trend",
            "趋势来源为 stable + Low 回退，不可作为有效观测",
        )

    parsed: list[tuple[int, Fraction]] = []
    months_seen: set[int] = set()
    has_missing_value = False
    for point in series.points:
        if not isinstance(point, TrendPoint):
            raise InvalidScoreInput("趋势输入无效：观测项须为 TrendPoint")
        index = _month_index(point.month)
        if index in months_seen:
            raise InvalidScoreInput(f"趋势月份重复：{point.month}")
        months_seen.add(index)
        if is_missing(point.value):
            has_missing_value = True
            continue
        value = parse_decimal(point.value, "趋势值")
        if value < _ZERO:
            raise InvalidScoreInput("趋势值无效：不能为负")
        parsed.append((index, Fraction(value)))

    if has_missing_value:
        return _missing("trend", "趋势序列存在缺失月份值，来源不完整，不出趋势分")
    if len(parsed) < 24:
        return _missing(
            "trend",
            f"趋势序列不足 24 个完整自然月（当前 {len(parsed)} 个月），不出趋势分",
        )

    parsed.sort(key=lambda item: item[0])
    latest = parsed[-24:]
    if any(b[0] - a[0] != 1 for a, b in zip(latest, latest[1:])):
        return _missing(
            "trend",
            "趋势序列最近 24 个自然月不完整（月份不连续），不出趋势分",
        )

    first_mean = sum((value for _, value in latest[:12]), Fraction(0)) / 12
    last_mean = sum((value for _, value in latest[12:]), Fraction(0)) / 12
    if first_mean == 0:
        return _missing(
            "trend",
            "前 12 月均值为零，无法计算趋势比值，不出趋势分",
        )

    ratio = last_mean / first_mean
    if ratio >= Fraction(3, 2):
        score = Decimal("100")
    elif ratio >= Fraction(13, 10):
        score = Decimal("90")
    elif ratio > Fraction(11, 10):
        score = Decimal("80")
    elif ratio >= Fraction(1):
        score = Decimal("70")
    elif ratio >= Fraction(9, 10):
        score = Decimal("60")
    elif ratio >= Fraction(3, 4):
        score = Decimal("30")
    else:
        score = _ZERO

    ratio_decimal = to_decimal(ratio)
    details = (
        ("first_mean", to_decimal(first_mean)),
        ("last_mean", to_decimal(last_mean)),
        ("ratio", ratio_decimal),
        ("months_used", 24),
    )
    return _result("trend", ratio_decimal, score, details)


# ---------------------------------------------------------------------------
# 竞争维度：前 30 个有效结果按 ASIN 去重，CR3 上限含端点
# ---------------------------------------------------------------------------

_UNKNOWN_BRANDS = frozenset(
    {"", "unknown", "未知", "未知品牌", "无品牌", "none", "n/a", "na"}
)


def _normalize_aliases(
    aliases: Mapping[str, str] | None,
) -> dict[str, str]:
    if aliases is None:
        return {}
    if not isinstance(aliases, Mapping):
        raise InvalidScoreInput("品牌别名映射无效：须为映射")
    result: dict[str, str] = {}
    for key, value in aliases.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise InvalidScoreInput("品牌别名映射无效：键和值须为文本")
        normalized_key = key.strip().casefold()
        normalized_value = value.strip().casefold()
        if not normalized_key or not normalized_value:
            raise InvalidScoreInput("品牌别名映射无效：键和值不能为空")
        result[normalized_key] = normalized_value
    return result


def _normalize_brand(value: object, aliases: Mapping[str, str]) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidScoreInput("品牌无效：须为文本或 None")
    normalized = value.strip().casefold()
    if normalized in _UNKNOWN_BRANDS:
        return None
    canonical = aliases.get(normalized, normalized)
    if canonical in _UNKNOWN_BRANDS:
        return None
    return canonical


def score_competition(
    listings: Iterable[CompetitorListing] | None,
    *,
    aliases: Mapping[str, str] | None = None,
) -> DimensionScore:
    """按 selection_score_v1.0 计算竞争得分。

    取前 30 个有效结果，按 ASIN 去重；品牌去首尾空白并统一大小写，仅按
    显式映射合并别名；排除未知品牌，具名商品至少 20 件，否则缺分。
    """
    if listings is None:
        return _missing("competition", "竞争数据缺失，不出竞争分")
    if isinstance(listings, (str, bytes, bytearray)) or not isinstance(
        listings, Iterable
    ):
        raise InvalidScoreInput("竞争输入无效：须为搜索结果序列")
    alias_map = _normalize_aliases(aliases)

    first_30: list[CompetitorListing] = []
    for item in listings:
        if not isinstance(item, CompetitorListing):
            raise InvalidScoreInput("竞争输入无效：搜索结果须为 CompetitorListing")
        if item.asin is not None and not isinstance(item.asin, str):
            raise InvalidScoreInput("ASIN 无效：须为文本或 None")
        if item.brand is not None and not isinstance(item.brand, str):
            raise InvalidScoreInput("品牌无效：须为文本或 None")
        asin = item.asin.strip() if isinstance(item.asin, str) else ""
        if not asin:
            continue
        if len(first_30) < 30:
            first_30.append(item)

    seen_asins: set[str] = set()
    duplicates = 0
    unknown_brand_excluded = 0
    brand_counts: dict[str, int] = {}
    for item in first_30:
        asin_key = item.asin.strip().casefold()
        if asin_key in seen_asins:
            duplicates += 1
            continue
        seen_asins.add(asin_key)
        brand = _normalize_brand(item.brand, alias_map)
        if brand is None:
            unknown_brand_excluded += 1
            continue
        brand_counts[brand] = brand_counts.get(brand, 0) + 1

    named_products = sum(brand_counts.values())
    top3_products = sum(sorted(brand_counts.values(), reverse=True)[:3])
    details = (
        ("named_products", named_products),
        ("top3_products", top3_products),
        ("duplicate_asins_ignored", duplicates),
        ("unknown_brand_excluded", unknown_brand_excluded),
    )
    if named_products < 20:
        return _missing(
            "competition",
            f"具名商品至少 20 件，清洗后仅 {named_products} 件，不出竞争分",
            details,
        )

    cr3 = Fraction(top3_products, named_products)
    if cr3 <= Fraction(1, 5):
        score = Decimal("100")
    elif cr3 <= Fraction(3, 10):
        score = Decimal("90")
    elif cr3 <= Fraction(2, 5):
        score = Decimal("80")
    elif cr3 <= Fraction(1, 2):
        score = Decimal("70")
    elif cr3 <= Fraction(3, 5):
        score = Decimal("60")
    elif cr3 <= Fraction(7, 10):
        score = Decimal("40")
    elif cr3 <= Fraction(4, 5):
        score = Decimal("20")
    else:
        score = _ZERO

    ratio_decimal = to_decimal(cr3)
    return _result("competition", ratio_decimal, score, details)


# ---------------------------------------------------------------------------
# 利润维度：实际利润率减目标利润率（百分点），下限含端点
# ---------------------------------------------------------------------------


def score_profit(profit: ProfitInput | None) -> DimensionScore:
    """按 selection_score_v1.0 计算利润得分。

    利润率 = 净利润 / 售价 × 100%，差值为实际利润率减本次目标利润率（默认 25%）。
    售价为零或缺必要售价、成本、费用时缺分；示例测算不得用于真实推荐。
    """
    if profit is None:
        return _missing("profit", "利润数据缺失，不出利润分")
    if not isinstance(profit, ProfitInput):
        raise InvalidScoreInput("利润输入无效：须为 ProfitInput")
    if not isinstance(profit.example_only, bool):
        raise InvalidScoreInput("利润输入无效：example_only 须为布尔值")
    if profit.example_only:
        return _missing(
            "profit",
            "明确选择的示例测算不得用于真实推荐，不出利润分",
        )

    currency = require_text(profit.currency, "币种").upper()
    if currency != "USD":
        raise InvalidScoreInput("利润输入无效：首版仅支持 USD 币种")

    target_raw = profit.target_margin_percent
    if target_raw is None:
        target = Decimal("25")
    else:
        target = parse_decimal(target_raw, "目标利润率")
    if target < _ZERO or target > Decimal("100"):
        raise InvalidScoreInput("目标利润率须在 0～100 之间")

    required_fields = (
        ("price", "售价"),
        ("product_cost", "成本"),
        ("commission", "佣金"),
        ("fba_fee", "FBA 配送费"),
        ("storage_fee", "仓储费"),
        ("shipping_fee", "运费"),
        ("tariff", "关税"),
    )
    parsed: dict[str, Decimal] = {}
    missing_fields: list[str] = []
    for attribute, label in required_fields:
        raw = getattr(profit, attribute)
        if is_missing(raw):
            missing_fields.append(label)
            continue
        value = parse_decimal(raw, label)
        if value < _ZERO:
            raise InvalidScoreInput(f"{label}无效：不能为负")
        parsed[attribute] = value

    if missing_fields:
        return _missing(
            "profit",
            f"缺少必要售价、成本或费用：{'、'.join(missing_fields)}，不出利润分",
        )

    price = parsed["price"]
    if price == 0:
        return _missing("profit", "售价为零，无法计算利润率（分母为 0），不出利润分")

    total_deductions = sum(
        (
            Fraction(parsed[attribute])
            for attribute in (
                "product_cost",
                "commission",
                "fba_fee",
                "storage_fee",
                "shipping_fee",
                "tariff",
            )
        ),
        Fraction(0),
    )
    net_profit = Fraction(price) - total_deductions
    margin_percent = net_profit / Fraction(price) * 100
    gap_points = margin_percent - Fraction(target)

    if gap_points >= 15:
        score = Decimal("100")
    elif gap_points >= 10:
        score = Decimal("90")
    elif gap_points >= 5:
        score = Decimal("80")
    elif gap_points >= 0:
        score = Decimal("70")
    elif gap_points >= -5:
        score = Decimal("50")
    elif gap_points >= -15:
        score = Decimal("30")
    else:
        score = _ZERO

    gap_decimal = to_decimal(gap_points)
    details = (
        ("net_profit", to_decimal(net_profit)),
        ("profit_margin_percent", to_decimal(margin_percent)),
        ("target_margin_percent", to_decimal(Fraction(target))),
        ("margin_gap_points", gap_decimal),
    )
    return _result("profit", gap_decimal, score, details)


# ---------------------------------------------------------------------------
# 供应链维度：独立有效供应商数量，数量下限含端点
# ---------------------------------------------------------------------------


def score_supply_chain(
    result: SupplySearchResult | Iterable[SupplierQuote] | None,
    requirement: SupplyRequirement | None = None,
) -> DimensionScore:
    """按 selection_score_v1.0 计算供应链得分。

    限同品同规格、正报价、币种明确、满足目标价、MOQ 与适用最低金额条件；
    跨币种须有换算依据；ERP 报价须启用且有效；明确不合规者剔除。
    按独立供应商去重计数，成功查询无有效供应商为 0，查询失败或无法判定
    有效性时缺分。
    """
    if result is None:
        return _missing("supply_chain", "供应链寻源结果缺失，不出供应链分")

    if requirement is None:
        raise InvalidScoreInput("供应链评分缺少寻源需求（SupplyRequirement）")
    if not isinstance(requirement, SupplyRequirement):
        raise InvalidScoreInput("寻源需求无效：须为 SupplyRequirement")

    req_product = require_text(requirement.product_name, "产品名称").casefold()
    req_spec = require_text(requirement.spec, "规格").casefold()
    req_currency = require_text(requirement.target_currency, "目标币种").upper()
    target_price = parse_decimal(requirement.target_price, "目标价")
    if target_price < _ZERO:
        raise InvalidScoreInput("目标价无效：不能为负")
    quantity = requirement.quantity
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise InvalidScoreInput("寻源数量无效：须为正整数")

    if isinstance(result, SupplySearchResult):
        if not isinstance(result.query_succeeded, bool) or not isinstance(
            result.validity_determined, bool
        ):
            raise InvalidScoreInput("供应链结果无效：查询状态须为布尔值")
        if result.query_succeeded is False:
            detail = result.reason or "查询失败"
            return _missing(
                "supply_chain",
                f"供应链查询失败，无法确定有效供应商：{detail}",
            )
        if result.validity_determined is False:
            return _missing(
                "supply_chain",
                "供应链查询无法判定报价有效性，不出供应链分",
            )
        if isinstance(result.quotes, (str, bytes, bytearray)) or result.quotes is None:
            raise InvalidScoreInput("供应链结果无效：quotes 须为报价序列")
        try:
            quotes: tuple[object, ...] = tuple(result.quotes)
        except TypeError as exc:
            raise InvalidScoreInput("供应链结果无效：quotes 须为报价序列") from exc
    elif isinstance(result, (str, bytes, bytearray)):
        raise InvalidScoreInput("供应链输入无效：须为查询结果或报价序列")
    else:
        try:
            quotes = tuple(result)
        except TypeError as exc:
            raise InvalidScoreInput(
                "供应链输入无效：须为查询结果或报价序列"
            ) from exc

    target_price_fraction = Fraction(target_price)
    quantity_fraction = Fraction(quantity)

    eligible: dict[tuple[str, str], tuple[str, object]] = {}
    excluded = 0
    duplicates = 0

    for quote in quotes:
        if not isinstance(quote, SupplierQuote):
            raise InvalidScoreInput("供应商报价无效：须为 SupplierQuote")

        if not isinstance(quote.source, str) or not quote.source.strip():
            raise InvalidScoreInput("报价来源无效：须为 erp 或 external")
        source = quote.source.strip().casefold()
        if source not in ("erp", "external"):
            raise InvalidScoreInput(f"不支持的报价来源：{quote.source}")

        for attribute in ("enabled", "valid", "compliant"):
            value = getattr(quote, attribute)
            if value is not None and not isinstance(value, bool):
                raise InvalidScoreInput(f"报价 {attribute} 须为布尔值或 None")

        # 供应商独立身份：缺失身份无法去重，按不合格报价剔除。
        supplier_id = optional_text(quote.supplier_id, "供应商编号")
        supplier_name = optional_text(quote.supplier_name, "供应商名称")
        if supplier_id is not None:
            identity = ("id", supplier_id.casefold())
        elif supplier_name is not None:
            identity = ("name", supplier_name.casefold())
        else:
            excluded += 1
            continue

        # 同品同规格。
        if is_missing(quote.product_name) or is_missing(quote.spec):
            excluded += 1
            continue
        product_name = optional_text(quote.product_name, "报价产品名称") or ""
        spec = optional_text(quote.spec, "报价规格") or ""
        if (
            product_name.casefold() != req_product
            or spec.casefold() != req_spec
        ):
            excluded += 1
            continue

        # 正报价与明确币种。
        if is_missing(quote.unit_price):
            excluded += 1
            continue
        unit_price = parse_decimal(quote.unit_price, "供应商报价")
        if unit_price <= _ZERO:
            excluded += 1
            continue
        if is_missing(quote.currency):
            excluded += 1
            continue
        if not isinstance(quote.currency, str):
            raise InvalidScoreInput("报价币种无效：须为文本")
        currency = quote.currency.strip().upper()

        # ERP 专属字段：必须显式启用且有效；外部寻源不强制。
        if source == "erp":
            if quote.enabled is not True or quote.valid is not True:
                excluded += 1
                continue
        else:
            if quote.enabled is False or quote.valid is False:
                excluded += 1
                continue
        # 明确不合规者剔除（任何来源）。
        if quote.compliant is False:
            excluded += 1
            continue

        # 跨币种须有换算依据，再与目标价比较。
        converted_price = Fraction(unit_price)
        if currency != req_currency:
            if is_missing(quote.fx_rate_to_target):
                excluded += 1
                continue
            fx_rate = parse_decimal(quote.fx_rate_to_target, "汇率")
            if fx_rate <= _ZERO:
                excluded += 1
                continue
            fx_source = optional_text(quote.fx_source, "汇率来源")
            fx_date = optional_text(quote.fx_date, "汇率日期")
            if fx_source is None or fx_date is None:
                excluded += 1
                continue
            converted_price = Fraction(unit_price) * Fraction(fx_rate)
        if converted_price > target_price_fraction:
            excluded += 1
            continue

        # MOQ 与适用最低金额条件。
        if is_missing(quote.moq):
            excluded += 1
            continue
        moq = parse_decimal(quote.moq, "最小起订量")
        if moq <= _ZERO or Fraction(moq) > quantity_fraction:
            excluded += 1
            continue

        if quote.min_order_amount is not None:
            if is_missing(quote.min_order_amount):
                raise InvalidScoreInput("最低金额条件无效：不能为空白")
            min_amount = parse_decimal(quote.min_order_amount, "最低金额条件")
            if min_amount < _ZERO:
                raise InvalidScoreInput("最低金额条件无效：不能为负")
            order_amount = Fraction(unit_price) * quantity_fraction
            if order_amount < Fraction(min_amount):
                excluded += 1
                continue

        if identity in eligible:
            duplicates += 1
            continue
        eligible[identity] = (source, quote.compliant)

    valid_suppliers = len(eligible)
    external_pending_review = sum(
        1
        for source, compliant in eligible.values()
        if source == "external" and compliant is None
    )
    details = (
        ("valid_suppliers", valid_suppliers),
        ("excluded_quotes", excluded),
        ("duplicates_ignored", duplicates),
        ("external_pending_review", external_pending_review),
    )

    if valid_suppliers >= 8:
        score = Decimal("100")
    elif valid_suppliers >= 6:
        score = Decimal("90")
    elif valid_suppliers >= 4:
        score = Decimal("80")
    elif valid_suppliers >= 3:
        score = Decimal("70")
    elif valid_suppliers >= 2:
        score = Decimal("50")
    elif valid_suppliers == 1:
        score = Decimal("30")
    else:
        score = _ZERO

    return _result("supply_chain", Decimal(valid_suppliers), score, details)


__all__ = [
    "score_competition",
    "score_demand",
    "score_profit",
    "score_supply_chain",
    "score_trend",
]
