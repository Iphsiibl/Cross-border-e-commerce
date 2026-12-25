"""T-210 / FR-017 双端交互的服务端固定离线样本与场景白名单。

口径与依据：
- **样本路径由服务端固定**：本模块只从包内固定路径读取（``OFFLINE_SAMPLE_PATH``
  与 ``research.competition`` 已随包的授权离线样本），客户端、CLI 与 Web 均
  不得传入路径（Q-016、Q-171、Q-208；T-208 路由层同样拦截路径键）；
- **离线样本只覆盖关键词「宠物饮水机」**（ACC-010）：趋势、利润与寻源口径沿用
  已确认的 ACC-135／136／137 离线算例；竞品、评论、类目、关键词与供应商样本
  复用包内已验收的授权离线样本，本模块不重复收录。其他关键词按包内按关键词
  索引的样本执行，无数据时如实标注数据缺失，不编造（C-04、S-001 §9.7）；
- **场景由服务端声明**：``default`` 九阶段全部完成，``category_failure``
  复现 ACC-021 的类目穿透工具失败，``trend_down`` 复现 ACC-103 的趋势下行
  提前终止（后续七阶段跳过）。场景只影响服务端固定的样本与工具，不接受
  任何路径参数；
- **只读、可并发**：本模块不写文件、不联网、不持有可变共享状态。
"""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from research.competition.catalog import (
    COMPETITORS_FILE,
    load_json_mapping,
    resolve_data_path,
)
from research.margin import FbaFeeEntry, FbaFeeTable
from research.market import MarketSample, MarketSampleItem
from research.pipeline import (
    DEFAULT_PIPELINE_TOOLS,
    MarginRequest,
    PipelineSample,
    PipelineTools,
    SourcingRequest,
)
from research.score import SupplyRequirement, TrendPoint, TrendSeries
from research.sourcing import PriceRange

from decimal import Decimal

#: 服务端固定的离线样本文件路径（客户端不可覆盖）。
OFFLINE_SAMPLE_PATH = (
    Path(__file__).resolve().parent / "data" / "offline_sample.json"
)

#: 完整九阶段场景。
SCENARIO_DEFAULT = "default"
#: ACC-021 场景：类目穿透工具执行失败，其余阶段继续。
SCENARIO_CATEGORY_FAILURE = "category_failure"
#: ACC-103 场景：趋势方向 down，趋势分析后提前终止，后续七阶段跳过。
SCENARIO_TREND_DOWN = "trend_down"

#: 服务端允许的场景白名单。
SCENARIO_IDS: tuple[str, ...] = (
    SCENARIO_DEFAULT,
    SCENARIO_CATEGORY_FAILURE,
    SCENARIO_TREND_DOWN,
)

#: 场景的中文说明（页面与 CLI 共用）。
SCENARIO_LABELS: Mapping[str, str] = MappingProxyType(
    {
        SCENARIO_DEFAULT: "完整调研（九阶段）",
        SCENARIO_CATEGORY_FAILURE: "类目穿透失败（ACC-021）",
        SCENARIO_TREND_DOWN: "趋势下行提前终止（ACC-103）",
    }
)


class InterfaceInputError(ValueError):
    """交互层输入非法：消息可读，不含内部路径、堆栈或密钥。"""


def _require_mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise InterfaceInputError(f"{label}格式无效")
    return value


def _require_text(source: Mapping[str, Any], key: str, label: str) -> str:
    value = source.get(key)
    if not isinstance(value, str) or not value.strip():
        raise InterfaceInputError(f"{label}缺失或格式无效")
    return value.strip()


def _require_number(source: Mapping[str, Any], key: str, label: str) -> Decimal:
    raw = _require_text(source, key, label)
    try:
        value = Decimal(raw)
    except ArithmeticError:
        raise InterfaceInputError(f"{label}必须是数字") from None
    if not value.is_finite():
        raise InterfaceInputError(f"{label}必须是有限数字")
    return value


def _require_int(source: Mapping[str, Any], key: str, label: str) -> int:
    """读取整数口径；接受 JSON 整数或十进制文本。"""
    value = source.get(key)
    if isinstance(value, bool):
        raise InterfaceInputError(f"{label}必须是整数")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = Decimal(value.strip())
        except ArithmeticError:
            raise InterfaceInputError(f"{label}必须是整数") from None
        if parsed.is_finite() and parsed == parsed.to_integral_value():
            return int(parsed)
        raise InterfaceInputError(f"{label}必须是整数")
    raise InterfaceInputError(f"{label}缺失或格式无效")


def _read_offline_sample() -> Mapping[str, Any]:
    """读取服务端固定的离线样本文件。"""
    try:
        raw = OFFLINE_SAMPLE_PATH.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        raise InterfaceInputError("离线样本不可用，暂时无法执行调研") from None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise InterfaceInputError("离线样本格式无效，暂时无法执行调研") from None
    return _require_mapping(parsed, "离线样本")


def load_offline_sample() -> Mapping[str, Any]:
    """返回离线样本内容（只读映射）。"""
    return MappingProxyType(dict(_read_offline_sample()))


def sample_keyword() -> str:
    """返回离线样本覆盖的关键词。"""
    return _require_text(_read_offline_sample(), "keyword", "离线样本关键词")


def validate_scenario(scenario: object) -> str:
    """校验场景标识；只接受服务端声明的白名单值。"""
    if scenario is None:
        return SCENARIO_DEFAULT
    if not isinstance(scenario, str) or scenario.strip() not in SCENARIO_IDS:
        raise InterfaceInputError(
            "未知场景：可选 " + "、".join(SCENARIO_IDS)
        )
    return scenario.strip()


def _month_sequence(start_month: str, count: int) -> tuple[str, ...]:
    """生成从起始月起的连续自然月序列。"""
    try:
        year_text, month_text = start_month.split("-", 1)
        year = int(year_text)
        month = int(month_text)
    except (AttributeError, ValueError):
        raise InterfaceInputError("离线样本起始月格式无效") from None
    months: list[str] = []
    for _ in range(count):
        months.append(f"{year:04d}-{month:02d}")
        month += 1
        if month > 12:
            month = 1
            year += 1
    return tuple(months)


def _build_trend_series(sample: Mapping[str, Any], variant: str) -> TrendSeries:
    trend = _require_mapping(sample.get("trend"), "离线样本趋势")
    series_map = _require_mapping(trend.get("series"), "离线样本趋势序列")
    variant_map = _require_mapping(series_map.get(variant), "离线样本趋势序列")
    count = trend.get("months")
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise InterfaceInputError("离线样本趋势月数无效")
    start_month = _require_text(trend, "start_month", "离线样本起始月")
    months = _month_sequence(start_month, count)
    half = count // 2
    first = _require_number(variant_map, "first_half_mean", "离线样本前段均值")
    second = _require_number(variant_map, "second_half_mean", "离线样本后段均值")
    points = tuple(
        TrendPoint(months[index], first if index < half else second)
        for index in range(count)
    )
    return TrendSeries(points=points)


def _build_fee_table(sample: Mapping[str, Any]) -> FbaFeeTable:
    raw = _require_mapping(sample.get("fee_table"), "离线样本费率表")
    entries_raw = raw.get("entries")
    if not isinstance(entries_raw, list) or not entries_raw:
        raise InterfaceInputError("离线样本费率表缺少条目")
    entries = tuple(
        FbaFeeEntry(
            site=_require_text(item, "site", "离线样本费率表条目站点"),
            category=_require_text(item, "category", "离线样本费率表条目类目"),
            size_tier=_require_text(item, "size_tier", "离线样本费率表条目尺寸档"),
            effective_from=_require_text(
                item, "effective_from", "离线样本费率表条目生效日"
            ),
            effective_to=_require_text(
                item, "effective_to", "离线样本费率表条目失效日"
            ),
            fulfillment_fee=_require_text(
                item, "fulfillment_fee", "离线样本费率表条目配送费"
            ),
        )
        for item in entries_raw
        if isinstance(item, Mapping)
    )
    if len(entries) != len(entries_raw):
        raise InterfaceInputError("离线样本费率表条目格式无效")
    return FbaFeeTable(
        version=_require_text(raw, "version", "离线样本费率表版本"),
        source=_require_text(raw, "source", "离线样本费率表来源"),
        entries=entries,
    )


def _build_margin_request(sample: Mapping[str, Any]) -> MarginRequest:
    raw = _require_mapping(sample.get("margin"), "离线样本利润口径")
    return MarginRequest(
        price=_require_text(raw, "price", "离线样本售价"),
        cost=_require_text(raw, "cost", "离线样本成本"),
        size_tier=_require_text(raw, "size_tier", "离线样本尺寸档"),
        category=_require_text(raw, "category", "离线样本类目"),
        shipping_fee=_require_text(raw, "shipping_fee", "离线样本运费"),
        tax_rate=_require_text(raw, "tax_rate", "离线样本税率"),
        storage_fee=_require_text(raw, "storage_fee", "离线样本仓储费"),
        effective_on=_require_text(raw, "effective_on", "离线样本生效日"),
        fee_table=_build_fee_table(sample),
        example=bool(raw.get("example", False)),
    )


def _build_sourcing_request(sample: Mapping[str, Any]) -> SourcingRequest:
    raw = _require_mapping(sample.get("sourcing"), "离线样本寻源口径")
    price_range = _require_mapping(raw.get("price_range"), "离线样本价格区间")
    requirement = _require_mapping(raw.get("requirement"), "离线样本供应链需求")
    return SourcingRequest(
        product_name=_require_text(raw, "product_name", "离线样本产品名"),
        price_range=PriceRange(
            min=_require_text(price_range, "min", "离线样本价格下限"),
            max=_require_text(price_range, "max", "离线样本价格上限"),
            currency=_require_text(price_range, "currency", "离线样本币种"),
        ),
        moq=_require_int(raw, "moq", "离线样本起订量"),
        platform=_require_text(raw, "platform", "离线样本平台"),
        requirement=SupplyRequirement(
            product_name=_require_text(
                requirement, "product_name", "离线样本供应链产品名"
            ),
            spec=_require_text(requirement, "spec", "离线样本供应链规格"),
            target_price=_require_number(
                requirement, "target_price", "离线样本供应链目标价"
            ),
            quantity=_require_int(
                requirement, "quantity", "离线样本供应链数量"
            ),
            target_currency=_require_text(
                requirement, "target_currency", "离线样本供应链目标币种"
            ),
        ),
    )


def _build_market_sample(sample: Mapping[str, Any]) -> MarketSample | None:
    """从包内授权竞品样本派生市场概览样本，不重复造数。"""
    payload = load_json_mapping(resolve_data_path(COMPETITORS_FILE, None))
    if payload is None:
        return None
    products = payload.get("products")
    if not isinstance(products, list) or not products:
        return None
    items: list[MarketSampleItem] = []
    for product in products:
        if not isinstance(product, Mapping):
            continue
        items.append(
            MarketSampleItem(
                asin=product.get("asin"),
                title=product.get("title"),
                price=product.get("price"),
                rating=product.get("rating"),
                review_count=product.get("review_count"),
                brand=product.get("brand"),
                is_new=False,
            )
        )
    if not items:
        return None
    return MarketSample(
        items=tuple(items),
        available=True,
        source=str(payload.get("source") or "Amazon 搜索结果（离线样本）"),
        data_updated_at=sample.get("data_updated_at"),
    )


def build_pipeline_sample(
    scenario: str = SCENARIO_DEFAULT, keyword: str | None = None
) -> PipelineSample:
    """按场景构造服务端固定的离线样本。

    - 关键词命中离线样本覆盖范围时使用完整固定样本；
    - 未命中时只使用包内按关键词索引的授权样本（无数据时如实降级）；
    - 任何情况下都不接受调用方传入的路径。
    """
    checked = validate_scenario(scenario)
    sample = _read_offline_sample()
    if keyword is not None and keyword.strip() != sample_keyword():
        return PipelineSample()

    trend_variant = (
        SCENARIO_TREND_DOWN if checked == SCENARIO_TREND_DOWN else SCENARIO_DEFAULT
    )
    trend_section = _require_mapping(sample.get("trend"), "离线样本趋势")
    market = _build_market_sample(sample)
    updated_at = sample.get("data_updated_at")
    stage_updated_at = {
        key: updated_at
        for key in (
            "market_overview",
            "trend",
            "category",
            "competitors",
            "reviews",
            "keywords",
            "profit",
            "suppliers",
            "score",
        )
        if isinstance(updated_at, str) and updated_at
    }
    return PipelineSample(
        market=market,
        trend=_build_trend_series(sample, trend_variant),
        trend_start_month=_require_text(trend_section, "start_month", "离线样本起始月"),
        trend_end_month=_require_text(trend_section, "end_month", "离线样本结束月"),
        trend_data_updated_at=(
            updated_at if isinstance(updated_at, str) and updated_at else None
        ),
        margin=_build_margin_request(sample),
        sourcing=_build_sourcing_request(sample),
        stage_updated_at=stage_updated_at,
    )


def _failing_category(*args: Any, **kwargs: Any) -> object:
    """复现 ACC-021：类目穿透工具不可用。

    异常原文不进入事件、阶段记录与报告（T-209 已按 S-001 §11.3 隐藏）。
    """
    raise RuntimeError("类目穿透示例服务不可用")


def build_pipeline_tools(scenario: str = SCENARIO_DEFAULT) -> PipelineTools:
    """按场景返回服务端固定的上游工具集合。"""
    checked = validate_scenario(scenario)
    if checked == SCENARIO_CATEGORY_FAILURE:
        return replace(DEFAULT_PIPELINE_TOOLS, category=_failing_category)
    return DEFAULT_PIPELINE_TOOLS


__all__ = [
    "OFFLINE_SAMPLE_PATH",
    "SCENARIO_CATEGORY_FAILURE",
    "SCENARIO_DEFAULT",
    "SCENARIO_IDS",
    "SCENARIO_LABELS",
    "SCENARIO_TREND_DOWN",
    "InterfaceInputError",
    "build_pipeline_sample",
    "build_pipeline_tools",
    "load_offline_sample",
    "sample_keyword",
    "validate_scenario",
]
