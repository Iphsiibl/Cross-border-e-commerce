"""T-208 / FR-002 并发与幂等：只读路由无共享写状态，最终状态可核对。

先于实现编写：运行 ``python -m pytest -q tests/research/tools`` 应先失败。
覆盖：
- 多线程屏障同时发起九类单工具路由，每个请求只调用对应目标工具一次；
- 同请求重复调用结果一致（幂等），结果与嵌套结构不可变；
- 并发混合成功与降级请求互不污染，模型与工具调用次数与最终状态可核对。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from types import MappingProxyType

import pytest

from tools_support import (
    KEYWORD,
    SITE,
    SINGLE_TOOL_KEYS,
    RecordingLLM,
    ToolSpy,
    call_counts,
    make_spies,
    profit_additional_params,
    single_tool_requests,
)
from research.tools import RouteKind, RouteRequest, route_request


def test_parallel_single_tool_routes_only_call_their_target_tools():
    spies = make_spies()
    llm = RecordingLLM(response="不应被调用")
    requests = {
        key: RouteRequest(
            intent=key,
            keyword=KEYWORD,
            marketplace=SITE,
            additional_params={"shared_key": "unchanged"},
        )
        for key in SINGLE_TOOL_KEYS
    }
    repeats = 3
    jobs = [
        key
        for key in SINGLE_TOOL_KEYS
        for _ in range(repeats)
    ]
    barrier = threading.Barrier(len(jobs))

    def run(intent: str) -> tuple[str, object]:
        barrier.wait(timeout=5)
        return intent, route_request(requests[intent], llm=llm, tools=spies)

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        outcomes = list(pool.map(run, jobs))

    assert len(outcomes) == len(jobs)
    for intent, result in outcomes:
        assert result.route is RouteKind.SINGLE_TOOL
        assert result.tool == intent
        assert result.intent == intent
        assert result.degraded is False
        assert dict(result.data) == {"tool": intent, "structured": True}

    # 每个目标工具恰好被调用 repeats 次，且没有任何通用问答调用。
    assert call_counts(spies) == {
        key: repeats for key in SINGLE_TOOL_KEYS
    }
    assert llm.calls == []

    # 最终状态可核对：共享请求参数未被改写。
    for request in requests.values():
        assert request.additional_params == {"shared_key": "unchanged"}
        assert request.keyword == KEYWORD
        assert request.marketplace == SITE


def test_repeated_profit_route_is_idempotent_and_result_is_immutable():
    request = RouteRequest(
        intent="profit",
        keyword=KEYWORD,
        marketplace=SITE,
        additional_params=profit_additional_params(),
        original_input="计算一下卖 $29.99 的利润",
    )
    snapshot = dict(request.additional_params)

    results = [route_request(request) for _ in range(5)]

    assert all(result == results[0] for result in results)
    first = results[0]
    assert first.route is RouteKind.SINGLE_TOOL
    assert first.tool == "profit"
    assert first.degraded is False
    assert first.data["net_profit"] == "13.7715"
    assert first.data["fba_fee_breakdown"]["fba_fee"] == "3.22"
    assert first.data["display_values"]["利润率"] == "45.92%"

    # 结果对象与嵌套结构不可变。
    assert isinstance(first.data, MappingProxyType)
    with pytest.raises(TypeError):
        first.data["net_profit"] = "0"  # type: ignore[index]
    with pytest.raises(TypeError):
        first.data["fba_fee_breakdown"]["fba_fee"] = "0"  # type: ignore[index]
    with pytest.raises(AttributeError):
        first.data["annotations"].append("篡改")  # type: ignore[attr-defined]

    # 序列化结果可用于 JSON 输出，且不改变附加参数。
    payload = first.to_dict()
    encoded = json.dumps(payload, ensure_ascii=False)
    assert "13.7715" in encoded
    assert payload["data"]["net_profit"] == "13.7715"
    assert dict(request.additional_params) == snapshot
    assert request.original_input == "计算一下卖 $29.99 的利润"


def test_concurrent_degraded_and_success_routes_do_not_cross_contaminate():
    competitor_spy = ToolSpy("competitor", error=RuntimeError("boom"))
    tools = {"competitor": competitor_spy}
    llm = RecordingLLM(response="通用问答回答")
    profit_request = RouteRequest(
        intent="profit",
        keyword=KEYWORD,
        marketplace=SITE,
        additional_params=profit_additional_params(),
        original_input="计算利润",
    )
    profit_snapshot = dict(profit_request.additional_params)
    competitor_request = RouteRequest(
        intent="competitor",
        keyword=KEYWORD,
        marketplace=SITE,
        original_input="分析竞品",
    )
    jobs = [("profit", profit_request)] * 5 + [
        ("competitor", competitor_request)
    ] * 5
    barrier = threading.Barrier(len(jobs))

    def run(job: tuple[str, RouteRequest]) -> tuple[str, object]:
        intent, request = job
        barrier.wait(timeout=5)
        return intent, route_request(request, llm=llm, tools=tools)

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        outcomes = list(pool.map(run, jobs))

    profit_results = [
        result for intent, result in outcomes if intent == "profit"
    ]
    competitor_results = [
        result for intent, result in outcomes if intent == "competitor"
    ]

    assert len(profit_results) == 5
    for result in profit_results:
        assert result.route is RouteKind.SINGLE_TOOL
        assert result.tool == "profit"
        assert result.degraded is False
        assert result.degradation_reason is None
        assert result.data["net_profit"] == "13.7715"
        assert result.answer is None
        assert result.text is None

    assert len(competitor_results) == 5
    for result in competitor_results:
        assert result.route is RouteKind.QNA
        assert result.degraded is True
        assert result.degradation_reason == "competitor 工具失败已降级"
        assert result.data is None
        assert result.original_input == "分析竞品"
        assert result.answer.text == "通用问答回答"
        assert "competitor 工具失败已降级" in result.text

    # 最终状态可核对：调用次数精确、输入参数未被改写、降级结果幂等。
    assert len(competitor_spy.calls) == 5
    assert len(llm.calls) == 5
    assert all("分析竞品" in prompt for prompt in llm.calls)
    assert dict(profit_request.additional_params) == profit_snapshot
    assert competitor_request.additional_params == {}

    repeat = route_request(competitor_request, llm=llm, tools=tools)
    assert repeat == competitor_results[0]
    assert len(competitor_spy.calls) == 6
    assert len(llm.calls) == 6


def test_parallel_real_tool_routes_for_all_nine_intents_stay_consistent():
    requests = single_tool_requests()
    barrier = threading.Barrier(len(SINGLE_TOOL_KEYS))

    def run(intent: str):
        barrier.wait(timeout=5)
        return intent, route_request(requests[intent])

    with ThreadPoolExecutor(max_workers=len(SINGLE_TOOL_KEYS)) as pool:
        outcomes = list(pool.map(run, SINGLE_TOOL_KEYS))

    for intent, result in outcomes:
        assert result.route is RouteKind.SINGLE_TOOL
        assert result.tool == intent
        assert result.degraded is False
        assert isinstance(result.data, Mapping)
        assert result.data
        assert result.text is None

    by_intent = dict(outcomes)
    assert by_intent["profit"].data["net_profit"] == "13.7715"
    assert by_intent["score"].data["overall_score"] == "73.5"
    assert by_intent["market_overview"].data["total_product_count"] == 2
    assert by_intent["trend"].data["direction"] == "up"
    assert by_intent["supplier"].data["available"] is True

    # 并发结果与顺序单次调用一致。
    sequential_profit = route_request(requests["profit"])
    assert sequential_profit == by_intent["profit"]
