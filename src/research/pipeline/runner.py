"""T-209 / FR-003、FR-012、FR-013 九阶段调研编排与报告生成。

口径：
- 阶段顺序固定为市场概览 → 趋势分析 → 类目穿透 → 竞品分析 → 评论分析 →
  关键词研究 → 利润测算 → 供应商寻源 → 综合评分（FR-003）；
- 评论分析复用竞品分析返回的 ASIN 列表，不重复抓取（ACC-105）；
- 趋势方向为 down 时在趋势分析后终止；利润率低于目标时在利润测算后终止；
  提前终止仍生成报告，后续阶段标记为跳过（Q-017、ACC-103、ACC-104、ACC-125）；
- 单个工具抛出异常时仅该阶段标记失败并附降级说明，不中断流程，也不按
  趋势下行触发终止（ACC-021）；
- 售价或成本缺失时由利润测算工具返回补充请求，不代入示例默认值，不触发
  真实终止（Q-018、ACC-105）；
- 报告生成器超时、抛异常或返回空/非文本时降级为九阶段 JSON 汇总，降级
  原因不含异常原文、堆栈或密钥（ACC-124）；
- 只读本地状态，可安全并发调用；首版站点仅 US，密钥只从环境变量读取且
  不进入报告或结果对象（Q-008、Q-016）。
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from typing import Any

from finance.precision import display_percent
from research.config import ResearchConfig, load_config, validate_site
from research.margin import MarginEstimate
from research.score import (
    CompetitorListing,
    DemandObservation,
    ProfitInput,
    SupplierQuote,
    SupplySearchResult,
    TrendSeries,
)
from research.sourcing import (
    COMPARISON_EMPTY,
    CONFIDENCE_LOW,
    SUPPLIER_DATA_SOURCE,
    SupplierSourcingResult,
)

from .models import (
    DEFAULT_PIPELINE_TOOLS,
    REPORT_FORMAT_JSON_SUMMARY,
    REPORT_FORMAT_MARKDOWN,
    STAGE_LABELS,
    STAGE_ORDER,
    TERMINATION_PROFIT_BELOW_TARGET,
    TERMINATION_TREND_DOWN,
    MarginRequest,
    PipelineEvent,
    PipelineInputError,
    PipelineResult,
    PipelineSample,
    PipelineTools,
    ReportContext,
    StageKey,
    StageRecord,
    StageStatus,
    Termination,
)
from .report import build_degraded_summary, render_markdown_report

#: 趋势方向判定阈值（FR-005：比值小于 0.9 判为 down）。
_TREND_DOWN_THRESHOLD = "0.9"
#: 报告生成器超时阈值默认秒数。
_DEFAULT_REPORT_TIMEOUT = 10.0


def _is_positive_timeout(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if not math.isfinite(value):
        return False
    return value > 0


def _empty_sourcing_result(keyword: str) -> SupplierSourcingResult:
    """样本未提供寻源请求时的空结果，不触发默认目录查询或编造报价。"""
    return SupplierSourcingResult(
        product_name=keyword,
        platform=None,
        suppliers=(),
        groups=(),
        price_range=None,
        comparison_mode=COMPARISON_EMPTY,
        unified_currency=None,
        exchange_rate=None,
        confidence=CONFIDENCE_LOW,
        message="未提供供应商寻源请求，按无匹配供应商处理",
        notes=("未提供供应商寻源请求，未查询默认供应商样本",),
        data_source=SUPPLIER_DATA_SOURCE,
    )


def _supplier_query_failure_reason(result: SupplierSourcingResult) -> str | None:
    """区分样本缺失/未找到产品与成功查询但无匹配供应商。"""
    message = result.message or ""
    if "未找到产品" in message or "文件缺失或无法读取" in message:
        return message
    return None


def _to_supplier_quote(
    result: SupplierSourcingResult,
    supplier: Any,
    target_currency: object,
) -> SupplierQuote:
    fx_rate: object = None
    fx_source: object = None
    fx_date: object = None
    exchange_rate = getattr(result, "exchange_rate", None)
    if exchange_rate is not None:
        base = str(getattr(exchange_rate, "base", "")).upper()
        quote_currency = str(getattr(exchange_rate, "quote", "")).upper()
        supplier_currency = str(getattr(supplier, "currency", "")).upper()
        if (
            supplier_currency == base
            and quote_currency == str(target_currency).upper()
        ):
            fx_rate = exchange_rate.rate
            fx_source = exchange_rate.source
            fx_date = exchange_rate.as_of
    return SupplierQuote(
        supplier_id=getattr(supplier, "supplier_id", None),
        product_name=result.product_name,
        spec=getattr(supplier, "spec", None),
        unit_price=getattr(supplier, "price", None),
        currency=getattr(supplier, "currency", None),
        moq=getattr(supplier, "min_order_qty", None),
        supplier_name=getattr(supplier, "name", None),
        min_order_amount=getattr(supplier, "min_order_amount", None),
        fx_rate_to_target=fx_rate,
        fx_source=fx_source,
        fx_date=fx_date,
        source="external",
        enabled=None,
        valid=None,
        compliant=None,
    )


def _supply_chain_input(
    sample: PipelineSample,
    supplier_result: Any,
) -> SupplySearchResult | None:
    """把供应商寻源结果映射为评分输入；需求缺失或查询失败时不出供应链分。"""
    if sample.sourcing is None:
        return None
    requirement = sample.sourcing.requirement
    if requirement is None or supplier_result is None:
        return None
    if not isinstance(supplier_result, SupplierSourcingResult):
        return None
    if supplier_result.empty:
        failure_reason = _supplier_query_failure_reason(supplier_result)
        if failure_reason is not None:
            return SupplySearchResult(
                quotes=(),
                query_succeeded=False,
                validity_determined=True,
                reason=failure_reason,
            )
        return SupplySearchResult(
            quotes=(),
            query_succeeded=True,
            validity_determined=True,
            reason=supplier_result.message or None,
        )
    quotes = tuple(
        _to_supplier_quote(supplier_result, supplier, requirement.target_currency)
        for supplier in supplier_result.suppliers
    )
    if any(
        not str(getattr(supplier, "spec", "") or "").strip()
        or not str(getattr(supplier, "currency", "") or "").strip()
        for supplier in supplier_result.suppliers
    ):
        return SupplySearchResult(
            quotes=(),
            query_succeeded=True,
            validity_determined=False,
            reason="供应商报价缺少规格或币种，无法判定有效性",
        )
    return SupplySearchResult(
        quotes=quotes,
        query_succeeded=True,
        validity_determined=True,
    )


def _demand_input(
    keyword: str,
    site: str,
    competitor_result: Any,
) -> list[DemandObservation] | None:
    """从竞品分析结果提取 FR-007 月销量观测。"""
    if competitor_result is None:
        return None
    competitors = getattr(competitor_result, "competitors", ()) or ()
    competitor_site = getattr(competitor_result, "site", None) or site
    observations: list[DemandObservation] = []
    for competitor in competitors:
        estimated = getattr(competitor, "estimated_sales", None)
        period = getattr(estimated, "period", None) if estimated is not None else None
        observations.append(
            DemandObservation(
                asin=getattr(competitor, "asin", None),
                estimated_monthly_sales=getattr(competitor, "monthly_sales", None),
                period=period,
                site=competitor_site,
                keyword=keyword,
                source="market",
            )
        )
    return observations


def _trend_input(
    sample: PipelineSample,
    trend_result: Any,
) -> TrendSeries | None:
    """趋势来源不可用或回退时使用不可用序列，确保不产生有效趋势分。"""
    if trend_result is None:
        return None
    if (
        not getattr(trend_result, "available", False)
        or not isinstance(sample.trend, TrendSeries)
    ):
        return TrendSeries.unavailable(getattr(trend_result, "reason", None))
    return sample.trend


def _competition_input(
    sample: PipelineSample,
    market_result: Any,
) -> list[CompetitorListing] | None:
    """从市场概览样本提取竞争维度的 ASIN 与品牌列表。"""
    if market_result is None or not getattr(market_result, "available", False):
        return None
    if sample.market is None or not getattr(sample.market, "available", False):
        return None
    return [
        CompetitorListing(
            asin=getattr(item, "asin", None),
            brand=getattr(item, "brand", None),
        )
        for item in sample.market.items
    ]


def _profit_input(
    profit_result: Any,
    config: ResearchConfig,
) -> ProfitInput | None:
    if not isinstance(profit_result, MarginEstimate):
        return None
    return profit_result.to_profit_input(
        target_margin_percent=config.target_profit_margin
    )


def _resolve_data_updated_at(
    key: StageKey,
    result: Any,
    sample: PipelineSample,
) -> str | None:
    value = getattr(result, "data_updated_at", None)
    if isinstance(value, str) and value.strip():
        return value
    return sample.stage_updated_at.get(key.value)


def _generate_report_with_timeout(
    generator: Callable[[ReportContext], object],
    context: ReportContext,
    timeout: float,
) -> str | None:
    """在守护线程中调用报告生成器；超时、异常或无效输出返回 None。"""
    holder: dict[str, object] = {}

    def invoke() -> None:
        try:
            holder["output"] = generator(context)
        except Exception as exc:  # noqa: BLE001 - 异常按降级处理，不泄露原文
            holder["error"] = exc

    worker = threading.Thread(
        target=invoke,
        name="research-report-generator",
        daemon=True,
    )
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        return None
    if "error" in holder:
        return None
    output = holder.get("output")
    if isinstance(output, str) and output.strip():
        return output
    return None


def run_research_pipeline(
    keyword: object,
    site: object = None,
    *,
    sample: PipelineSample | None = None,
    config: ResearchConfig | None = None,
    tools: PipelineTools | None = None,
    language: str = "zh",
    report_generator: Callable[[ReportContext], object] | None = None,
    report_timeout: float = _DEFAULT_REPORT_TIMEOUT,
    on_event: Callable[[PipelineEvent], object] | None = None,
) -> PipelineResult:
    """按固定九阶段执行调研并生成报告。"""
    if not isinstance(keyword, str) or not keyword.strip():
        raise PipelineInputError("关键词无效：须为非空文本")
    keyword_text = keyword.strip()
    if not isinstance(language, str):
        raise PipelineInputError("报告语言须为中文或英文")
    language = language.strip().lower().replace("_", "-").split("-")[0]
    language = {"中文": "zh", "english": "en", "英文": "en"}.get(language, language)
    if language not in ("zh", "en"):
        raise PipelineInputError("报告语言须为中文或英文")

    if sample is None:
        sample = PipelineSample()
    elif not isinstance(sample, PipelineSample):
        raise PipelineInputError("样本无效：须为 PipelineSample 或 None")

    if tools is None:
        tools = DEFAULT_PIPELINE_TOOLS
    elif not isinstance(tools, PipelineTools):
        raise PipelineInputError("工具集无效：须为 PipelineTools 或 None")

    if report_generator is not None and not callable(report_generator):
        raise PipelineInputError("报告生成器无效：须为可调用对象或 None")
    if not _is_positive_timeout(report_timeout):
        raise PipelineInputError("报告超时时间无效：须为大于 0 的秒数")
    if on_event is not None and not callable(on_event):
        raise PipelineInputError("事件回调无效：须为可调用对象或 None")

    loaded_config = load_config() if config is None else config
    if not isinstance(loaded_config, ResearchConfig):
        raise PipelineInputError("配置无效：须为 ResearchConfig 或 None")
    selected_site = (
        validate_site(loaded_config.site)
        if site is None
        else validate_site(site)
    )
    target_margin = loaded_config.target_profit_margin
    currency = loaded_config.currency

    order_by_key = {
        key: index for index, key in enumerate(STAGE_ORDER, start=1)
    }
    stages: list[StageRecord] = []
    events: list[PipelineEvent] = []
    stage_results: dict[StageKey, Any] = {}
    termination: Termination | None = None

    def emit(
        event: str,
        key: StageKey,
        status: StageStatus,
        note: str | None = None,
    ) -> None:
        item = PipelineEvent(
            event=event,
            stage_key=key,
            order=order_by_key[key],
            label=STAGE_LABELS[key],
            status=status,
            note=note,
        )
        events.append(item)
        if on_event is not None:
            on_event(item)

    def skip_stage(key: StageKey) -> StageRecord:
        record = StageRecord(
            key=key,
            order=order_by_key[key],
            label=STAGE_LABELS[key],
            status=StageStatus.SKIPPED,
            result=None,
            degradation_note=None,
            notes=("因提前终止跳过",),
            data_updated_at=None,
        )
        emit("stage_skipped", key, StageStatus.SKIPPED, note="因提前终止跳过")
        return record

    def execute_stage(key: StageKey) -> StageRecord:
        emit("stage_started", key, StageStatus.RUNNING)
        try:
            result = stage_call(key)
        except Exception:  # noqa: BLE001 - 工具异常可能包含内部配置，只发布阶段和处理结果
            note = (
                f"{key.value} failed. Remaining stages will continue."
                if language == "en"
                else f"{STAGE_LABELS[key]}工具执行失败，已降级，其余阶段继续执行"
            )
            record = StageRecord(
                key=key,
                order=order_by_key[key],
                label=STAGE_LABELS[key],
                status=StageStatus.FAILED,
                result=None,
                degradation_note=note,
                data_updated_at=sample.stage_updated_at.get(key.value),
            )
            emit("stage_failed", key, StageStatus.FAILED, note=note)
            return record
        stage_results[key] = result
        updated = _resolve_data_updated_at(key, result, sample)
        notes_value = getattr(result, "notes", ())
        notes = (
            tuple(str(item) for item in notes_value)
            if isinstance(notes_value, (tuple, list))
            else ()
        )
        record = StageRecord(
            key=key,
            order=order_by_key[key],
            label=STAGE_LABELS[key],
            status=StageStatus.COMPLETED,
            result=result,
            degradation_note=None,
            notes=notes,
            data_updated_at=updated,
        )
        emit("stage_completed", key, StageStatus.COMPLETED)
        return record

    def stage_call(key: StageKey) -> Any:
        if key is StageKey.MARKET_OVERVIEW:
            return tools.market_overview(
                keyword_text,
                selected_site,
                sample=sample.market,
                aliases=sample.competition_aliases,
            )
        if key is StageKey.TREND:
            return tools.trend(
                keyword_text,
                selected_site,
                sample.trend,
                start_month=sample.trend_start_month,
                end_month=sample.trend_end_month,
                data_updated_at=sample.trend_data_updated_at,
            )
        if key is StageKey.CATEGORY:
            return tools.category(
                sample.category_node,
                sample.category_depth,
                data_path=sample.category_path,
            )
        if key is StageKey.COMPETITORS:
            return tools.competitors(
                keyword=keyword_text,
                asins=sample.competitor_asins,
                site=selected_site,
                data_path=sample.competitor_path,
            )
        if key is StageKey.REVIEWS:
            competitor_result = stage_results.get(StageKey.COMPETITORS)
            raw_asins = (
                getattr(competitor_result, "asins", ())
                if competitor_result is not None
                else ()
            )
            asins = tuple(raw_asins or ())
            return tools.reviews(
                asins,
                selected_site,
                sample.max_reviews,
                reviews_path=sample.reviews_path,
                simulated_path=sample.simulated_path,
                allow_simulated_fallback=sample.allow_simulated_fallback,
            )
        if key is StageKey.KEYWORDS:
            return tools.keywords(
                keyword_text,
                selected_site,
                sample.max_keywords,
                suggestions_path=sample.suggestions_path,
                preset_path=sample.preset_path,
            )
        if key is StageKey.PROFIT:
            request = sample.margin if sample.margin is not None else MarginRequest()
            return tools.profit(
                price=request.price,
                cost=request.cost,
                size_tier=request.size_tier,
                category=request.category,
                site=request.site if request.site is not None else selected_site,
                currency=request.currency if request.currency is not None else currency,
                shipping_fee=request.shipping_fee,
                tax_rate=request.tax_rate,
                storage_fee=request.storage_fee,
                commission_rate=request.commission_rate,
                minimum_commission=request.minimum_commission,
                weight=request.weight,
                dimensions=request.dimensions,
                effective_on=request.effective_on,
                fee_table=request.fee_table,
                example=request.example,
            )
        if key is StageKey.SUPPLIERS:
            request = sample.sourcing
            if request is None:
                return _empty_sourcing_result(keyword_text)
            product_name = (
                request.product_name
                if request.product_name is not None
                else keyword_text
            )
            return tools.suppliers(
                product_name,
                price_range=request.price_range,
                moq=request.moq,
                platform=request.platform,
                suppliers_path=request.suppliers_path,
                exchange_rate=request.exchange_rate,
            )
        if key is StageKey.SCORE:
            requirement = (
                sample.sourcing.requirement if sample.sourcing is not None else None
            )
            return tools.score(
                keyword=keyword_text,
                site=selected_site,
                demand=_demand_input(
                    keyword_text,
                    selected_site,
                    stage_results.get(StageKey.COMPETITORS),
                ),
                trend=_trend_input(sample, stage_results.get(StageKey.TREND)),
                competition=_competition_input(
                    sample,
                    stage_results.get(StageKey.MARKET_OVERVIEW),
                ),
                profit=_profit_input(
                    stage_results.get(StageKey.PROFIT),
                    loaded_config,
                ),
                supply_chain=_supply_chain_input(
                    sample,
                    stage_results.get(StageKey.SUPPLIERS),
                ),
                supply_requirement=requirement,
                competition_aliases=sample.competition_aliases,
            )
        raise PipelineInputError(f"未知阶段：{key}")

    def trend_termination(result: Any) -> Termination | None:
        if not getattr(result, "available", False):
            return None
        direction = getattr(result, "direction", None)
        direction_value = getattr(direction, "value", direction)
        if str(direction_value).casefold() != "down":
            return None
        ratio = getattr(result, "ratio", None)
        ratio_text = "无" if ratio is None else format(ratio, "f")
        return Termination(
            kind=TERMINATION_TREND_DOWN,
            stage_key=StageKey.TREND,
            trigger_value="down",
            basis=(
                f"前后半段均值比值 {ratio_text} 低于趋势下行阈值 "
                f"{_TREND_DOWN_THRESHOLD}（FR-005：比值小于 0.9 判为 down）"
            ),
            suggestion="建议放弃该品类",
            threshold_source=f"FR-005 趋势方向阈值 {_TREND_DOWN_THRESHOLD}",
        )

    def profit_termination(result: Any) -> Termination | None:
        if not isinstance(result, MarginEstimate):
            return None
        if not result.complete or result.example_only:
            return None
        margin_value = result.profit_margin_percent
        if margin_value is None:
            return None
        if loaded_config.meets_profit_target(margin_value):
            return None
        displayed = display_percent(margin_value)
        target_text = format(target_margin, "f")
        return Termination(
            kind=TERMINATION_PROFIT_BELOW_TARGET,
            stage_key=StageKey.PROFIT,
            trigger_value=displayed,
            basis=(
                f"实际利润率 {displayed} 低于目标利润率 {target_text}%"
                "（按未舍入值比较，达到目标不终止）"
            ),
            suggestion="建议调整定价或放弃",
            threshold_source=(
                f"目标利润率 {target_text}%（FR-003 / FR-018，"
                "环境变量 RESEARCH_TARGET_MARGIN）"
            ),
        )

    for key in STAGE_ORDER:
        if termination is not None:
            stages.append(skip_stage(key))
            continue
        record = execute_stage(key)
        stages.append(record)
        if record.status is not StageStatus.COMPLETED:
            continue
        if key is StageKey.TREND:
            termination = trend_termination(record.result)
        elif key is StageKey.PROFIT:
            termination = profit_termination(record.result)

    stage_tuple = tuple(stages)
    degraded = False
    report_text: str | None = None
    if report_generator is None:
        try:
            generated = render_markdown_report(
                keyword=keyword_text,
                site=selected_site,
                stages=stage_tuple,
                language=language,
                termination=termination,
            )
        except Exception:  # noqa: BLE001 - 报告生成失败降级为 JSON 汇总
            generated = None
        if isinstance(generated, str) and generated.strip():
            report_text = generated
        else:
            degraded = True
    else:
        context = ReportContext(
            keyword=keyword_text,
            site=selected_site,
            stages=stage_tuple,
            language=language,
            termination=termination,
        )
        generated = _generate_report_with_timeout(
            report_generator,
            context,
            float(report_timeout),
        )
        if generated is None:
            degraded = True
        else:
            report_text = generated

    if degraded or report_text is None:
        report_text = build_degraded_summary(
            keyword=keyword_text,
            site=selected_site,
            stages=stage_tuple,
            language=language,
            termination=termination,
        )
        report_format = REPORT_FORMAT_JSON_SUMMARY
        degraded = True
    else:
        report_format = REPORT_FORMAT_MARKDOWN

    return PipelineResult(
        keyword=keyword_text,
        site=selected_site,
        stages=stage_tuple,
        language=language,
        termination=termination,
        report=report_text,
        report_format=report_format,
        degraded=degraded,
        events=tuple(events),
    )


__all__ = [
    "DEFAULT_PIPELINE_TOOLS",
    "MarginRequest",
    "PipelineEvent",
    "PipelineInputError",
    "PipelineResult",
    "PipelineSample",
    "PipelineTools",
    "ReportContext",
    "StageKey",
    "StageRecord",
    "StageStatus",
    "Termination",
    "run_research_pipeline",
]
