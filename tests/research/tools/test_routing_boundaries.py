"""T-208 / FR-002 路由边界：输入校验、参数透传、映射输入与完整调研路径。

先于实现编写：运行 ``python -m pytest -q tests/research/tools`` 应先失败。
覆盖：
- 非法请求与字段类型抛出可读 RouteInputError，不调用任何工具；
- FR-001 输出的 IntentResult 可直接作为路由输入，原始输入缺失时回退关键词；
- 单工具参数透传只取该工具支持的键，未知键忽略但保留在结果附加参数中；
- 供应商价格区间与汇率的映射输入按既有公开模型构造；
- 完整调研意图（full_pipeline）注入调用、失败降级与未接入提示；
- 工具抛出输入错误、工具返回非结构化结果、空白原始输入均安全降级。
"""

from __future__ import annotations

import pytest

from tools_support import (
    KEYWORD,
    SITE,
    RecordingLLM,
    StructuredStub,
    ToolSpy,
    call_counts,
    intent_result,
    make_spies,
    profit_additional_params,
)
from research.intent import Intent
from research.tools import (
    RouteInputError,
    RouteKind,
    RouteRequest,
    route_request,
)


@pytest.mark.parametrize(
    "bad_request",
    [
        None,
        123,
        "profit",
        [],
        {},
        {"keyword": KEYWORD},
        {"intent": 123},
        {"intent": None},
        {"intent": "profit", "keyword": 1},
        {"intent": "profit", "marketplace": 1},
        {"intent": "profit", "additional_params": ["x"]},
        {"intent": "profit", "original_input": 1},
        {"intent": "profit", "raw_input": 1},
    ],
)
def test_invalid_request_raises_route_input_error_without_calling_tools(bad_request):
    spies = make_spies()
    with pytest.raises(RouteInputError):
        route_request(bad_request, tools=spies)
    assert call_counts(spies) == {key: 0 for key in call_counts(spies)}


def test_route_request_field_validation_rejects_bad_types():
    with pytest.raises(RouteInputError):
        RouteRequest(intent=123)
    with pytest.raises(RouteInputError):
        RouteRequest(intent="profit", keyword=1)
    with pytest.raises(RouteInputError):
        RouteRequest(intent="profit", marketplace=1)
    with pytest.raises(RouteInputError):
        RouteRequest(intent="profit", additional_params=["x"])
    with pytest.raises(RouteInputError):
        RouteRequest(intent="profit", original_input=1)


def test_route_input_error_is_value_error():
    assert issubclass(RouteInputError, ValueError)


def test_intent_result_from_fr001_is_accepted_with_raw_input():
    request = intent_result(
        Intent.PROFIT,
        keyword=KEYWORD,
        marketplace=SITE,
        additional_params=profit_additional_params(),
    )
    raw_input = "计算一下卖 $29.99 的利润"

    result = route_request(request, raw_input=raw_input)

    assert result.route is RouteKind.SINGLE_TOOL
    assert result.tool == "profit"
    assert result.original_input == raw_input
    assert result.keyword == KEYWORD
    assert result.marketplace == SITE
    assert result.degraded is False
    assert result.data["net_profit"] == "13.7715"


def test_intent_result_without_raw_input_falls_back_to_keyword():
    request = intent_result(
        Intent.SCORE,
        keyword=KEYWORD,
        marketplace=SITE,
        additional_params={
            "demand": 90,
            "trend": 70,
            "competition": 60,
            "profit": 80,
            "supply_chain": 50,
        },
    )

    result = route_request(request)

    assert result.route is RouteKind.SINGLE_TOOL
    assert result.tool == "score"
    assert result.original_input == KEYWORD
    assert result.data["overall_score"] == "73.5"


def test_mapping_request_with_raw_input_alias_is_accepted():
    result = route_request(
        {
            "intent": "qna",
            "keyword": KEYWORD,
            "marketplace": SITE,
            "additional_params": {},
            "raw_input": "宠物饮水机适合新手吗",
        },
        llm=RecordingLLM(response="适合，但需评估竞争"),
    )

    assert result.route is RouteKind.QNA
    assert result.original_input == "宠物饮水机适合新手吗"
    assert result.text == "适合，但需评估竞争"


def test_raw_input_parameter_must_be_text_when_given():
    request = intent_result(Intent.QNA, keyword=KEYWORD)
    with pytest.raises(RouteInputError):
        route_request(request, raw_input=123)


def test_unsupported_marketplace_degrades_when_tool_rejects_site():
    llm = RecordingLLM(response="通用问答回答")

    result = route_request(
        RouteRequest(
            intent="competitor",
            keyword=KEYWORD,
            marketplace="UK",
            original_input="英国站竞品分析",
        ),
        llm=llm,
    )

    assert result.route is RouteKind.QNA
    assert result.degraded is True
    assert result.degradation_reason == "competitor 工具失败已降级"
    assert result.marketplace == "UK"
    assert result.original_input == "英国站竞品分析"
    assert result.answer.text == "通用问答回答"


def test_real_tool_input_error_degrades_with_marker_and_preserves_input():
    llm = RecordingLLM(response="通用问答回答")
    request = RouteRequest(
        intent="profit",
        keyword=KEYWORD,
        marketplace=SITE,
        additional_params=profit_additional_params(price="不是数字"),
        original_input="算一下利润",
    )

    result = route_request(request, llm=llm)

    assert result.route is RouteKind.QNA
    assert result.degraded is True
    assert result.degradation_reason == "profit 工具失败已降级"
    assert result.original_input == "算一下利润"
    assert result.data is None
    assert result.answer.text == "通用问答回答"
    assert len(llm.calls) == 1


def test_unknown_additional_params_are_ignored_by_tool_but_preserved_in_result():
    spies = make_spies()
    request = RouteRequest(
        intent="competitor",
        keyword=KEYWORD,
        marketplace=SITE,
        additional_params={"asins": ["B0PET00001"], "unsupported_key": "keep"},
    )

    result = route_request(request, tools=spies)

    assert result.route is RouteKind.SINGLE_TOOL
    assert result.degraded is False
    assert "unsupported_key" not in spies["competitor"].calls[0]
    assert result.additional_params["unsupported_key"] == "keep"
    with pytest.raises(TypeError):
        result.additional_params["new_key"] = "x"  # type: ignore[index]


def test_supplier_adapter_builds_price_range_and_exchange_rate_mappings():
    price_request = RouteRequest(
        intent="supplier",
        keyword=KEYWORD,
        marketplace=SITE,
        additional_params={
            "platform": "1688",
            "price_range": {"min": "30", "max": "36", "currency": "CNY"},
        },
    )
    filtered = route_request(price_request)

    assert filtered.route is RouteKind.SINGLE_TOOL
    assert filtered.tool == "supplier"
    assert filtered.degraded is False
    suppliers = filtered.data["suppliers"]
    assert len(suppliers) == 2
    assert [item["price"] for item in suppliers] == ["31.00", "35.00"]
    assert filtered.data["comparison_mode"] == "single_currency"
    assert filtered.data["unified_currency"] == "CNY"

    fx_request = RouteRequest(
        intent="supplier",
        keyword=KEYWORD,
        marketplace=SITE,
        additional_params={
            "exchange_rate": {
                "base": "CNY",
                "quote": "USD",
                "rate": "0.14",
                "source": "测试汇率",
                "as_of": "2026-06-01",
            }
        },
    )
    unified = route_request(fx_request)

    assert unified.route is RouteKind.SINGLE_TOOL
    assert unified.degraded is False
    assert unified.data["comparison_mode"] == "unified_currency"
    assert unified.data["unified_currency"] == "USD"
    assert unified.data["exchange_rate"]["source"] == "测试汇率"
    assert unified.data["exchange_rate"]["as_of"] == "2026-06-01"


def test_non_structured_tool_result_degrades_instead_of_returning_garbage():
    spies = make_spies(competitor=ToolSpy("competitor", result=object()))
    llm = RecordingLLM(response="通用问答回答")

    result = route_request(
        RouteRequest(
            intent="competitor",
            keyword=KEYWORD,
            marketplace=SITE,
            original_input="竞品分析",
        ),
        llm=llm,
        tools=spies,
    )

    assert result.route is RouteKind.QNA
    assert result.degraded is True
    assert result.degradation_reason == "competitor 工具失败已降级"
    assert result.answer.text == "通用问答回答"


def test_degraded_route_with_blank_original_input_returns_unavailable_notice():
    spies = make_spies(
        competitor=ToolSpy("competitor", error=RuntimeError("boom"))
    )

    result = route_request(
        RouteRequest(intent="competitor", keyword="", original_input=""),
        llm=RecordingLLM(response="不应被调用"),
        tools=spies,
    )

    assert result.route is RouteKind.QNA
    assert result.degraded is True
    assert result.degradation_reason == "competitor 工具失败已降级"
    assert result.answer is not None
    assert result.answer.available is False
    assert result.answer.text == "问答服务暂不可用"
    assert "competitor 工具失败已降级" in result.text


def test_full_pipeline_intent_invokes_injected_pipeline_only():
    calls: list[tuple[object, object]] = []

    def pipeline(keyword: object, marketplace: object) -> object:
        calls.append((keyword, marketplace))
        return StructuredStub("full_pipeline")

    spies = make_spies()
    llm = RecordingLLM(response="不应被调用")

    result = route_request(
        RouteRequest(
            intent="full_pipeline",
            keyword=KEYWORD,
            marketplace=SITE,
            original_input="完整调研宠物饮水机",
        ),
        llm=llm,
        pipeline=pipeline,
        tools=spies,
    )

    assert result.route is RouteKind.FULL_PIPELINE
    assert result.intent == "full_pipeline"
    assert result.tool is None
    assert result.degraded is False
    assert result.degradation_reason is None
    assert result.answer is None
    assert result.text is None
    assert dict(result.data) == {"tool": "full_pipeline", "structured": True}
    assert calls == [(KEYWORD, SITE)]
    assert llm.calls == []
    assert call_counts(spies) == {key: 0 for key in call_counts(spies)}


def test_full_pipeline_exception_degrades_to_qna_with_marker():
    def pipeline(keyword: object, marketplace: object) -> object:
        raise RuntimeError("pipeline exploded")

    spies = make_spies()
    llm = RecordingLLM(response="通用问答回答")

    result = route_request(
        RouteRequest(
            intent="full_pipeline",
            keyword=KEYWORD,
            marketplace=SITE,
            original_input="完整调研宠物饮水机",
        ),
        llm=llm,
        pipeline=pipeline,
        tools=spies,
    )

    assert result.route is RouteKind.QNA
    assert result.degraded is True
    assert result.degradation_reason == "full_pipeline 工具失败已降级"
    assert result.original_input == "完整调研宠物饮水机"
    assert result.answer.text == "通用问答回答"
    assert "pipeline exploded" not in repr(result.to_dict())
    assert call_counts(spies) == {key: 0 for key in call_counts(spies)}


@pytest.mark.parametrize(
    "pipeline_result",
    [None, object()],
    ids=["none", "non_structured_object"],
)
def test_full_pipeline_non_structured_result_degrades_to_qna_with_marker(
    pipeline_result,
):
    calls: list[tuple[object, object]] = []

    def pipeline(keyword: object, marketplace: object) -> object:
        calls.append((keyword, marketplace))
        return pipeline_result

    spies = make_spies()
    llm = RecordingLLM(response="通用问答回答")

    result = route_request(
        RouteRequest(
            intent="full_pipeline",
            keyword=KEYWORD,
            marketplace=SITE,
            original_input="完整调研宠物饮水机",
        ),
        llm=llm,
        pipeline=pipeline,
        tools=spies,
    )

    assert calls == [(KEYWORD, SITE)]
    assert result.route is RouteKind.QNA
    assert result.degraded is True
    assert result.degradation_reason == "full_pipeline 工具失败已降级"
    assert result.data is None
    assert result.tool is None
    assert result.original_input == "完整调研宠物饮水机"
    assert result.answer is not None
    assert result.answer.text == "通用问答回答"
    assert "full_pipeline 工具失败已降级" in result.text
    assert result.to_dict()["degraded"] is True
    assert result.to_dict()["data"] is None
    assert len(llm.calls) == 1
    assert "完整调研宠物饮水机" in llm.calls[0]
    assert call_counts(spies) == {key: 0 for key in call_counts(spies)}


def test_full_pipeline_without_injected_pipeline_degrades_with_reason():
    spies = make_spies()
    llm = RecordingLLM(response="通用问答回答")

    result = route_request(
        RouteRequest(
            intent="full_pipeline",
            keyword=KEYWORD,
            marketplace=SITE,
            original_input="完整调研宠物饮水机",
        ),
        llm=llm,
        tools=spies,
    )

    assert result.route is RouteKind.QNA
    assert result.degraded is True
    assert result.degradation_reason == "full_pipeline 流程未接入已降级"
    assert result.original_input == "完整调研宠物饮水机"
    assert result.answer.text == "通用问答回答"


def test_invalid_tools_override_raises_route_input_error():
    request = RouteRequest(intent="competitor", keyword=KEYWORD, marketplace=SITE)
    with pytest.raises(RouteInputError):
        route_request(request, tools=["not-a-mapping"])  # type: ignore[arg-type]
    with pytest.raises(RouteInputError):
        route_request(request, tools={"competitor": "not-callable"})


def test_qna_intent_result_uses_keyword_as_original_input_by_default():
    llm = RecordingLLM(response="这是通用回答")
    result = route_request(
        intent_result(Intent.QNA, keyword="选品要注意什么"),
        llm=llm,
    )

    assert result.route is RouteKind.QNA
    assert result.degraded is False
    assert result.original_input == "选品要注意什么"
    assert result.text == "这是通用回答"
    assert len(llm.calls) == 1
    assert "选品要注意什么" in llm.calls[0]
