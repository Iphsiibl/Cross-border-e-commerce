"""T-208 / FR-002 ACC-008：九类单工具意图路由并返回对应工具结构化结果。

先于实现编写：运行 ``python -m pytest -q tests/research/tools`` 应先失败，
实现后通过。要求：
- intent=profit、additional_params 含售价 29.99 USD 与成本 8.50 USD（明确
  选择的示例测算）路由到利润测算工具，返回含 FBA 费用明细、净利润、利润率
  键的结构化结果而非自然语言文本；
- 其余 8 种单工具意图各执行一次均返回对应工具的结构化结果；
- 每一种单工具意图只调用目标工具，不调用其他工具、通用问答或完整调研流程。
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from tools_support import (
    KEYWORD,
    SITE,
    SINGLE_TOOL_KEYS,
    call_counts,
    intent_result,
    make_spies,
    profit_additional_params,
    single_tool_requests,
)
from research.intent import Intent
from research.tools import RouteKind, RouteRequest, route_request


def _llm_must_not_be_called(prompt: str) -> str:
    raise AssertionError("单工具路由不应调用通用问答模型")


def _pipeline_must_not_be_called(*args: object) -> object:
    raise AssertionError("单工具路由不应调用完整调研 Pipeline")


def test_acc008_profit_example_returns_structured_fee_net_profit_and_margin_keys():
    request = intent_result(
        Intent.PROFIT,
        keyword=KEYWORD,
        marketplace=SITE,
        additional_params=profit_additional_params(),
    )

    result = route_request(
        request,
        raw_input="计算一下卖 $29.99 的利润",
        llm=_llm_must_not_be_called,
        pipeline=_pipeline_must_not_be_called,
    )

    assert result.route is RouteKind.SINGLE_TOOL
    assert result.tool == "profit"
    assert result.intent == "profit"
    assert result.degraded is False
    assert result.degradation_reason is None
    assert result.original_input == "计算一下卖 $29.99 的利润"
    assert result.keyword == KEYWORD
    assert result.marketplace == SITE

    # 结构化结果而非自然语言文本：没有 answer / text。
    assert result.answer is None
    assert result.text is None
    assert result.to_dict()["text"] is None
    assert result.to_dict()["answer"] is None
    assert isinstance(result.data, Mapping)
    assert not isinstance(result.data, str)

    data = result.data
    assert data["status"] == "已测算"
    assert data["example_only"] is True
    assert data["price"] == "29.99"
    assert data["cost"] == "8.50"
    assert data["currency"] == "USD"

    # FBA 费用明细：佣金、FBA 配送费、仓储费、运费、关税、总费用。
    breakdown = data["fba_fee_breakdown"]
    assert breakdown["commission"] == "4.4985"
    assert breakdown["fba_fee"] == "3.22"
    assert breakdown["storage_fee"] == "0"
    assert breakdown["shipping_fee"] == "0"
    assert breakdown["tariff"] == "0"
    assert breakdown["total_fees"] == "7.7185"
    assert breakdown["fba_fee"] == data["fba_fee"]

    # 净利润与利润率键。
    assert data["net_profit"] == "13.7715"
    assert data["profit_margin_percent"] is not None
    assert Decimal(str(data["profit_margin_percent"])).quantize(
        Decimal("0.01")
    ) == Decimal("45.92")

    display = data["display_values"]
    assert display["FBA 配送费"] == "3.22"
    assert display["净利润"] == "13.77"
    assert display["利润率"] == "45.92%"

    assert "示例测算" in data["annotations"]
    assert "佣金 15% 为估算" in data["annotations"]
    assert tuple(data["missing_fields"]) == ()

    payload = result.to_dict()
    assert payload["route"] == "single_tool"
    assert payload["tool"] == "profit"
    assert payload["data"]["net_profit"] == "13.7715"
    assert payload["data"]["fba_fee_breakdown"]["fba_fee"] == "3.22"


def _assert_tool_specific_result(tool: str, data: Mapping[str, object]) -> None:
    """核对每类工具返回的是该工具的结构化结果，而非其他工具的输出。"""
    if tool == "market_overview":
        assert data["keyword"] == KEYWORD
        assert data["marketplace"] == SITE
        assert data["total_product_count"] == 2
        assert data["price_stats"]["mean"] == "20"
        assert data["rating_stats"]["mean"] == "4.5"
        assert data["review_stats"]["total"] == 400
        assert data["new_product_count"] == 1
        assert data["new_product_ratio"] == "0.5"
        assert data["available"] is True
    elif tool == "trend":
        assert data["keyword"] == KEYWORD
        assert data["direction"] == "up"
        assert data["available"] is True
        assert Decimal(str(data["ratio"])) == Decimal("1.5")
        assert Decimal(str(data["growth_rate"])) == Decimal("50")
        assert len(data["trend_data"]) == 24
    elif tool == "category":
        assert data["found"] is True
        assert data["requested_node"] == "家居与厨房"
        assert data["depth"] == 1
        assert data["tree"][0]["name"] == "家居与厨房"
        assert data["tree"][0]["bsr_benchmark"]["label"] == "估计值"
        child_names = [child["name"] for child in data["tree"][0]["children"]]
        assert "宠物用品" in child_names
    elif tool == "competitor":
        assert data["keyword"] == KEYWORD
        assert data["competitor_count"] == 5
        assert list(data["asins"]) == [
            "B0PET00001",
            "B0PET00002",
            "B0PET00003",
            "B0PET00004",
            "B0PET00005",
        ]
        assert data["price_range"]["currency"] == "USD"
    elif tool == "review":
        assert list(data["asins"]) == ["B0PET00001"]
        assert data["site"] == SITE
        assert data["analyzed_review_count"] > 0
        assert "top_praise_points" in data
        assert "top_pain_points" in data
        assert "improvement_suggestions" in data
    elif tool == "keyword":
        assert data["seed_keyword"] == "pet water fountain"
        assert data["site"] == SITE
        assert data["max_keywords"] == 5
        assert len(data["keywords"]) == 5
        assert set(data["groups"]) == {"core", "long_tail", "low_competition"}
    elif tool == "profit":
        assert data["net_profit"] == "13.7715"
        assert data["fba_fee_breakdown"]["fba_fee"] == "3.22"
        assert data["display_values"]["利润率"] == "45.92%"
    elif tool == "supplier":
        assert data["product_name"] == KEYWORD
        assert data["available"] is True
        assert len(data["suppliers"]) == 6
        assert data["comparison_mode"] == "grouped_by_currency"
        assert "price" in data["suppliers"][0]
    elif tool == "score":
        assert data["score_version"] == "selection_score_v1.0"
        assert data["overall_score"] == "73.5"
        assert data["grade"] == "B"
        assert data["recommendation"] == "go"
        assert data["score_breakdown"]["demand"]["score"] == "90"
        assert data["weights"]["demand"] == "0.30"
    else:  # pragma: no cover - 防止新增意图漏断言
        raise AssertionError(f"未覆盖的工具意图：{tool}")


def test_acc008_other_eight_single_tool_intents_each_return_structured_result():
    requests = single_tool_requests()
    assert set(requests) == set(SINGLE_TOOL_KEYS)
    other_intents = [key for key in SINGLE_TOOL_KEYS if key != "profit"]
    assert len(other_intents) == 8

    for intent in other_intents:
        result = route_request(
            requests[intent],
            llm=_llm_must_not_be_called,
            pipeline=_pipeline_must_not_be_called,
        )
        assert result.route is RouteKind.SINGLE_TOOL, intent
        assert result.tool == intent, intent
        assert result.intent == intent, intent
        assert result.degraded is False, intent
        assert result.degradation_reason is None, intent
        assert result.answer is None, intent
        assert result.text is None, intent
        assert isinstance(result.data, Mapping), intent
        assert result.data, intent
        _assert_tool_specific_result(intent, result.data)


def test_acc008_each_single_tool_intent_invokes_only_its_target_tool():
    for intent in SINGLE_TOOL_KEYS:
        spies = make_spies()
        result = route_request(
            RouteRequest(
                intent=intent,
                keyword=KEYWORD,
                marketplace=SITE,
                original_input=f"请执行 {intent} 查询",
            ),
            llm=_llm_must_not_be_called,
            pipeline=_pipeline_must_not_be_called,
            tools=spies,
        )

        counts = call_counts(spies)
        assert counts == {
            key: (1 if key == intent else 0) for key in SINGLE_TOOL_KEYS
        }, (intent, counts)
        assert result.route is RouteKind.SINGLE_TOOL
        assert result.tool == intent
        assert result.degraded is False
        assert dict(result.data) == {"tool": intent, "structured": True}
        assert len(spies[intent].calls) == 1
