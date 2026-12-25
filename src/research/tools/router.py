"""T-208 / FR-002 意图路由：按意图分发到单工具、完整调研或通用问答。

依据 FR-002、S-001 §8.1.2、§7.1.2、§11.1 与 ACC-008、ACC-102：
- 输入为 FR-001 输出的意图分类结果（``IntentResult``），也可用
  ``RouteRequest`` 或映射表达；未知意图值按原样保留；
- 九类单工具意图分别只调用对应目标工具（FR-004～FR-012），并返回该工具
  的结构化结果（``to_dict()`` 的只读映射）；利润测算结果额外整理出
  ``fba_fee_breakdown``、``net_profit``、``profit_margin_percent`` 与
  ``display_values`` 键；
- 完整调研（full_pipeline）通过注入的 ``pipeline(keyword, marketplace)``
  调用 T-209 流程，避免 T-208 直接依赖尚未交付的模块；未注入或失败时按
  失败降级为通用问答并标明原因；
- 单工具失败（抛出异常或无法给出结构化结果）或意图不在工具映射中时，
  降级为通用问答（FR-014）并带固定标记：
  失败为 ``「<intent> 工具失败已降级」``，未知映射为
  ``「<intent> 无对应工具已降级」``；降级不改变用户原始输入；
- 单工具返回空结构属于正常结果，不触发降级（ACC-020）；
- 只读路由，无副作用；工具、流水线、模型调用均可替换注入，结果不可变，
  可安全并发调用。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from decimal import Decimal
from inspect import signature
from types import MappingProxyType

from research.competition import (
    analyze_competitors,
    analyze_reviews,
    build_category_tree,
)
from research.intent import (
    DEFAULT_LLM_TIMEOUT_SECONDS,
    GENERAL_ANSWER_UNAVAILABLE_NOTICE,
    GeneralAnswer,
    Intent,
    IntentResult,
    answer_general_question,
)
from research.margin import MarginEstimate, estimate_margin
from research.market import analyze_market_overview, analyze_trend
from research.score import compute_overall_score
from research.sourcing import (
    ExchangeRate,
    PriceRange,
    research_keywords,
    source_suppliers,
)

from .models import (
    FULL_PIPELINE_INTENT,
    PIPELINE_UNAVAILABLE_MARKER,
    QNA_INTENT,
    SINGLE_TOOL_INTENTS,
    TOOL_FAILURE_MARKER,
    TOOL_UNMAPPED_MARKER,
    RouteInputError,
    RouteKind,
    RouteRequest,
    RouteResult,
    freeze_mapping,
)

ToolCallable = Callable[..., object]
PipelineCallable = Callable[..., object]
LLMCallable = Callable[[str], object]

#: 九类单工具意图到已验收公开工具函数的默认映射（T-203～T-207）。
DEFAULT_TOOLS: Mapping[str, ToolCallable] = MappingProxyType(
    {
        "market_overview": analyze_market_overview,
        "trend": analyze_trend,
        "category": build_category_tree,
        "competitor": analyze_competitors,
        "review": analyze_reviews,
        "keyword": research_keywords,
        "profit": estimate_margin,
        "supplier": source_suppliers,
        "score": compute_overall_score,
    }
)


# ---------------------------------------------------------------------------
# 请求归一化与工具注册表
# ---------------------------------------------------------------------------


def _intent_text(intent: object) -> str:
    if isinstance(intent, Intent):
        return intent.value
    if isinstance(intent, str):
        return intent
    raise RouteInputError("意图必须为文本或 Intent")


def _coerce_request(request: object, raw_input: str | None) -> RouteRequest:
    if raw_input is not None and not isinstance(raw_input, str):
        raise RouteInputError("用户原始输入必须为文本或 None")

    if isinstance(request, RouteRequest):
        base = request
    elif isinstance(request, IntentResult):
        base = RouteRequest(
            intent=request.intent,
            keyword=request.keyword,
            marketplace=request.marketplace,
            additional_params=request.additional_params,
            original_input=(
                raw_input if raw_input is not None else request.keyword
            ),
        )
    elif isinstance(request, Mapping):
        if "intent" not in request:
            raise RouteInputError("路由请求必须包含 intent")
        raw_original = request.get("original_input")
        if raw_original is None:
            raw_original = request.get("raw_input")
        base = RouteRequest(
            intent=request.get("intent"),
            keyword=request.get("keyword", ""),
            marketplace=request.get("marketplace", "US"),
            additional_params=request.get("additional_params", {}),
            original_input=raw_original,
        )
    else:
        raise RouteInputError("路由请求须为 IntentResult、RouteRequest 或映射")

    original = raw_input if raw_input is not None else base.original_input
    if original is None:
        original = base.keyword
    return RouteRequest(
        intent=_intent_text(base.intent),
        keyword=base.keyword,
        marketplace=base.marketplace,
        additional_params=base.additional_params,
        original_input=original,
    )


def _resolve_tools(
    tools: Mapping[str, ToolCallable] | None,
) -> Mapping[str, ToolCallable]:
    if tools is None:
        return DEFAULT_TOOLS
    if not isinstance(tools, Mapping):
        raise RouteInputError("工具映射必须为映射或 None")
    merged: dict[str, ToolCallable] = dict(DEFAULT_TOOLS)
    for key, value in tools.items():
        if not isinstance(key, str):
            raise RouteInputError("工具映射的键必须为意图文本")
        if not callable(value):
            raise RouteInputError("工具映射的值必须为可调用对象")
        merged[key] = value
    return MappingProxyType(merged)


def _pick(
    params: Mapping[str, object], keys: tuple[str, ...]
) -> dict[str, object]:
    return {key: params[key] for key in keys if key in params}


# ---------------------------------------------------------------------------
# 单工具参数适配：只传对应工具声明支持的参数
# ---------------------------------------------------------------------------


def _invoke_market_overview(
    func: ToolCallable, request: RouteRequest
) -> object:
    return func(
        keyword=request.keyword,
        marketplace=request.marketplace,
        **_pick(
            request.additional_params,
            ("sample", "aliases", "top_brand_limit"),
        ),
    )


def _invoke_trend(func: ToolCallable, request: RouteRequest) -> object:
    return func(
        keyword=request.keyword,
        marketplace=request.marketplace,
        **_pick(
            request.additional_params,
            (
                "series",
                "start_month",
                "end_month",
                "data_source",
                "data_updated_at",
            ),
        ),
    )


def _invoke_category(func: ToolCallable, request: RouteRequest) -> object:
    params = request.additional_params
    node = params["node"] if "node" in params else (request.keyword or None)
    return func(
        node=node,
        **_pick(params, ("depth",)),
    )


def _invoke_competitor(func: ToolCallable, request: RouteRequest) -> object:
    params = request.additional_params
    site = params["site"] if "site" in params else request.marketplace
    return func(
        keyword=request.keyword,
        site=site,
        **_pick(params, ("asins",)),
    )


def _invoke_review(func: ToolCallable, request: RouteRequest) -> object:
    params = request.additional_params
    site = params["site"] if "site" in params else request.marketplace
    asins = (
        params["asins"] if "asins" in params else (request.keyword or None)
    )
    return func(
        asins=asins,
        site=site,
        **_pick(
            params,
            (
                "max_reviews",
                "allow_simulated_fallback",
            ),
        ),
    )


def _invoke_keyword(func: ToolCallable, request: RouteRequest) -> object:
    params = request.additional_params
    seed = (
        params["seed_keyword"]
        if "seed_keyword" in params
        else request.keyword
    )
    site = params["site"] if "site" in params else request.marketplace
    return func(
        seed_keyword=seed,
        site=site,
        **_pick(
            params,
            ("max_keywords",),
        ),
    )


def _invoke_profit(func: ToolCallable, request: RouteRequest) -> object:
    params = request.additional_params
    keys = (
        "price",
        "cost",
        "size_tier",
        "category",
        "site",
        "currency",
        "shipping_fee",
        "tax_rate",
        "storage_fee",
        "commission_rate",
        "minimum_commission",
        "weight",
        "dimensions",
        "effective_on",
        "fee_table",
        "example",
    )
    kwargs = _pick(params, keys)
    if "site" not in kwargs:
        kwargs["site"] = request.marketplace
    if "example" not in kwargs and "example_only" in params:
        kwargs["example"] = params["example_only"]
    return func(**kwargs)


def _coerce_price_range(value: object) -> object:
    if isinstance(value, Mapping):
        return PriceRange(
            min=value.get("min"),
            max=value.get("max"),
            currency=value.get("currency", "USD"),
        )
    return value


def _coerce_exchange_rate(value: object) -> object:
    if isinstance(value, Mapping):
        return ExchangeRate(
            base=value.get("base"),
            quote=value.get("quote"),
            rate=value.get("rate"),
            source=value.get("source"),
            as_of=value.get("as_of"),
        )
    return value


def _invoke_supplier(func: ToolCallable, request: RouteRequest) -> object:
    params = request.additional_params
    product_name = (
        params["product_name"]
        if "product_name" in params
        else request.keyword
    )
    kwargs = _pick(
        params,
        ("moq", "platform"),
    )
    if "price_range" in params:
        kwargs["price_range"] = _coerce_price_range(params["price_range"])
    if "exchange_rate" in params:
        kwargs["exchange_rate"] = _coerce_exchange_rate(
            params["exchange_rate"]
        )
    return func(product_name=product_name, **kwargs)


def _invoke_score(func: ToolCallable, request: RouteRequest) -> object:
    return func(
        keyword=request.keyword or None,
        **_pick(
            request.additional_params,
            (
                "demand",
                "trend",
                "competition",
                "profit",
                "supply_chain",
                "model_note",
            ),
        ),
    )


_ADAPTERS: Mapping[
    str, Callable[[ToolCallable, RouteRequest], object]
] = MappingProxyType(
    {
        "market_overview": _invoke_market_overview,
        "trend": _invoke_trend,
        "category": _invoke_category,
        "competitor": _invoke_competitor,
        "review": _invoke_review,
        "keyword": _invoke_keyword,
        "profit": _invoke_profit,
        "supplier": _invoke_supplier,
        "score": _invoke_score,
    }
)


# ---------------------------------------------------------------------------
# 结果结构化
# ---------------------------------------------------------------------------


def _decimal_text(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _margin_to_dict(result: MarginEstimate) -> dict[str, object]:
    """把 FR-010 利润测算结果整理为含 FBA 费用明细、净利润、利润率键的字典。"""
    breakdown = {
        "commission": _decimal_text(result.commission),
        "fba_fee": _decimal_text(result.fba_fee),
        "storage_fee": _decimal_text(result.storage_fee),
        "shipping_fee": _decimal_text(result.shipping_fee),
        "tariff": _decimal_text(result.tariff),
        "total_fees": _decimal_text(result.total_fees),
    }
    return {
        "status": result.status.value,
        "site": result.site,
        "currency": result.currency,
        "price": _decimal_text(result.price),
        "cost": _decimal_text(result.cost),
        "commission_rate": _decimal_text(result.commission_rate),
        "minimum_commission": _decimal_text(result.minimum_commission),
        "commission": _decimal_text(result.commission),
        "fba_fee": _decimal_text(result.fba_fee),
        "storage_fee": _decimal_text(result.storage_fee),
        "shipping_fee": _decimal_text(result.shipping_fee),
        "tariff": _decimal_text(result.tariff),
        "total_fees": _decimal_text(result.total_fees),
        "net_profit": _decimal_text(result.net_profit),
        "profit_margin_percent": _decimal_text(result.profit_margin_percent),
        "profit_margin_reason": result.profit_margin_reason,
        "fba_fee_breakdown": breakdown,
        "missing_fields": list(result.missing_fields),
        "missing_reasons": list(result.missing_reasons),
        "supplement_request": result.supplement_request,
        "annotations": list(result.annotations),
        "example_only": result.example_only,
        "size_tier": result.size_tier,
        "category": result.category,
        "effective_on": result.effective_on,
        "fee_table_version": result.fee_table_version,
        "fee_table_source": result.fee_table_source,
        "fee_effective_from": result.fee_effective_from,
        "fee_effective_to": result.fee_effective_to,
        "weight": _decimal_text(result.weight),
        "dimensions": result.dimensions,
        "display_values": dict(result.display_values()),
    }


def _serialize_tool_result(raw: object) -> Mapping[str, object]:
    if isinstance(raw, MarginEstimate):
        payload: object = _margin_to_dict(raw)
    else:
        to_dict = getattr(raw, "to_dict", None)
        if callable(to_dict):
            payload = to_dict()
        elif isinstance(raw, Mapping):
            payload = raw
        else:
            raise TypeError("工具结果不可结构化")
    if not isinstance(payload, Mapping):
        raise TypeError("工具结果不可结构化")
    return freeze_mapping(payload)


def _serialize_pipeline_result(raw: object) -> Mapping[str, object]:
    if isinstance(raw, Mapping):
        return freeze_mapping(raw)
    to_dict = getattr(raw, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return freeze_mapping(payload)
    raise TypeError("流程结果不可结构化")


# ---------------------------------------------------------------------------
# 路由主流程
# ---------------------------------------------------------------------------


def _answer(
    question: str, llm: LLMCallable | None, timeout: float
) -> GeneralAnswer:
    if not question.strip():
        return GeneralAnswer(
            text=GENERAL_ANSWER_UNAVAILABLE_NOTICE, available=False
        )
    return answer_general_question(question, llm=llm, timeout=timeout)


def _degrade(
    request: RouteRequest,
    intent: str,
    reason: str,
    llm: LLMCallable | None,
    timeout: float,
) -> RouteResult:
    answer = _answer(request.original_input or "", llm, timeout)
    return RouteResult(
        intent=intent,
        route=RouteKind.QNA,
        original_input=request.original_input or "",
        keyword=request.keyword,
        marketplace=request.marketplace,
        additional_params=request.additional_params,
        tool=None,
        data=None,
        answer=answer,
        degraded=True,
        degradation_reason=reason,
        raw_result=None,
    )


def _route_pipeline(
    request: RouteRequest,
    intent: str,
    pipeline: PipelineCallable | None,
    llm: LLMCallable | None,
    timeout: float,
) -> RouteResult:
    if pipeline is None:
        return _degrade(
            request,
            intent,
            PIPELINE_UNAVAILABLE_MARKER.format(intent=intent),
            llm,
            timeout,
        )
    try:
        language = request.additional_params.get("language")
        if language is None:
            original = request.original_input or ""
            chinese = any("\u4e00" <= c <= "\u9fff" for c in original)
            english = any(c.isascii() and c.isalpha() for c in original)
            language = "en" if english and not chinese else "zh"
        args = (request.keyword, request.marketplace)
        try:
            signature(pipeline).bind(*args, language=language)
        except (TypeError, ValueError):
            raw = pipeline(*args)
        else:
            raw = pipeline(*args, language=language)
        data = _serialize_pipeline_result(raw)
    except Exception:
        return _degrade(
            request,
            intent,
            TOOL_FAILURE_MARKER.format(intent=intent),
            llm,
            timeout,
        )
    return RouteResult(
        intent=intent,
        route=RouteKind.FULL_PIPELINE,
        original_input=request.original_input or "",
        keyword=request.keyword,
        marketplace=request.marketplace,
        additional_params=request.additional_params,
        tool=None,
        data=data,
        answer=None,
        degraded=False,
        degradation_reason=None,
        raw_result=raw,
    )


def _route_qna(
    request: RouteRequest,
    intent: str,
    llm: LLMCallable | None,
    timeout: float,
) -> RouteResult:
    answer = _answer(request.original_input or "", llm, timeout)
    return RouteResult(
        intent=intent,
        route=RouteKind.QNA,
        original_input=request.original_input or "",
        keyword=request.keyword,
        marketplace=request.marketplace,
        additional_params=request.additional_params,
        tool=None,
        data=None,
        answer=answer,
        degraded=False,
        degradation_reason=None,
        raw_result=None,
    )


def route_request(
    request: object,
    *,
    raw_input: str | None = None,
    llm: LLMCallable | None = None,
    timeout: float = DEFAULT_LLM_TIMEOUT_SECONDS,
    pipeline: PipelineCallable | None = None,
    tools: Mapping[str, ToolCallable] | None = None,
) -> RouteResult:
    """按意图把请求路由到完整调研、单工具查询或通用问答（FR-002）。

    - ``request`` 可为 FR-001 的 ``IntentResult``、``RouteRequest`` 或映射；
      ``raw_input`` 为未改写的用户原始输入，缺失时回退到请求的
      ``original_input`` 或 ``keyword``。
    - ``tools`` 可替换九类单工具函数（用于离线替身与只调用目标工具验证），
      未给出的意图沿用已验收的公开工具。
    - ``pipeline`` 为完整调研流程的注入入口，签名
      ``pipeline(keyword, marketplace, *, language)``，兼容双参数入口。
    - ``llm`` / ``timeout`` 用于通用问答与降级后的通用问答（FR-014）。
    """
    req = _coerce_request(request, raw_input)
    intent = _intent_text(req.intent)
    # 仅由受信任的工具注入选择离线样本。
    blocked = {"data_path", "reviews_path", "simulated_path", "suppliers_path",
               "suggestions_path", "preset_path"}
    if blocked.intersection(req.additional_params):
        clean = {k: v for k, v in req.additional_params.items() if k not in blocked}
        return _degrade(
            replace(req, additional_params=clean), intent,
            TOOL_FAILURE_MARKER.format(intent=intent), llm, timeout,
        )
    registry = _resolve_tools(tools)

    if intent == FULL_PIPELINE_INTENT:
        return _route_pipeline(req, intent, pipeline, llm, timeout)
    if intent == QNA_INTENT:
        return _route_qna(req, intent, llm, timeout)
    if intent not in SINGLE_TOOL_INTENTS or intent not in registry:
        return _degrade(
            req,
            intent,
            TOOL_UNMAPPED_MARKER.format(intent=intent),
            llm,
            timeout,
        )

    func = registry[intent]
    adapter = _ADAPTERS[intent]
    try:
        raw = adapter(func, req)
        data = _serialize_tool_result(raw)
    except Exception:
        return _degrade(
            req,
            intent,
            TOOL_FAILURE_MARKER.format(intent=intent),
            llm,
            timeout,
        )
    return RouteResult(
        intent=intent,
        route=RouteKind.SINGLE_TOOL,
        original_input=req.original_input or "",
        keyword=req.keyword,
        marketplace=req.marketplace,
        additional_params=req.additional_params,
        tool=intent,
        data=data,
        answer=None,
        degraded=False,
        degradation_reason=None,
        raw_result=raw,
    )


__all__ = [
    "DEFAULT_TOOLS",
    "route_request",
]
