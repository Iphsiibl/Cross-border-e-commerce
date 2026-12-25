"""T-208 / FR-002 ACC-102：工具失败与未知意图降级为通用问答并标明原因。

先于实现编写：运行 ``python -m pytest -q tests/research/tools`` 应先失败，
实现后通过。要求：
- 模拟竞品工具抛出异常，输入 intent=competitor，得到通用问答的回答文本并带
  「competitor 工具失败已降级」标记；
- 输入不在工具映射中的意图值 tool_x，同样降级为通用问答且保留原始输入；
- 降级不改变用户原始输入，不泄露异常原文、堆栈或提示词；
- 单工具返回空结构属于正常结果，不触发降级（ACC-020）。
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from tools_support import (
    KEYWORD,
    SITE,
    RecordingLLM,
    ToolSpy,
    call_counts,
    intent_result,
    make_spies,
    market_empty_sample,
)
from research.intent import Intent
from research.tools import RouteKind, RouteRequest, route_request


def test_acc102_competitor_tool_exception_degrades_to_qna_with_marker():
    secret_marker = "INTERNAL_SECRET_MARKER_42"
    spies = make_spies(
        competitor=ToolSpy(
            "competitor",
            error=RuntimeError(f"模拟竞品工具失败 {secret_marker}"),
        )
    )
    llm = RecordingLLM(response="这是一段通用问答的回答文本")
    original_input = "帮我对比一下宠物饮水机的竞品"

    result = route_request(
        RouteRequest(
            intent="competitor",
            keyword=KEYWORD,
            marketplace=SITE,
            additional_params={"asins": ["B0PET00001"]},
            original_input=original_input,
        ),
        llm=llm,
        tools=spies,
    )

    assert result.route is RouteKind.QNA
    assert result.intent == "competitor"
    assert result.tool is None
    assert result.degraded is True
    assert result.degradation_reason == "competitor 工具失败已降级"
    assert result.degradation_marker == "competitor 工具失败已降级"

    # 通用问答的回答文本原样保留；降级标记出现在结果文本与序列化结果中。
    assert result.answer is not None
    assert result.answer.available is True
    assert result.answer.text == "这是一段通用问答的回答文本"
    assert "competitor 工具失败已降级" in result.text
    assert "这是一段通用问答的回答文本" in result.text
    payload = result.to_dict()
    assert payload["route"] == "qna"
    assert payload["degraded"] is True
    assert payload["degradation_reason"] == "competitor 工具失败已降级"
    assert "competitor 工具失败已降级" in payload["text"]
    assert "这是一段通用问答的回答文本" in payload["text"]
    assert payload["answer"] == {
        "text": "这是一段通用问答的回答文本",
        "available": True,
    }

    # 降级为问答：不返回工具结构化数据，且只调用了目标工具一次。
    assert result.data is None
    assert result.raw_result is None
    assert call_counts(spies) == {
        key: (1 if key == "competitor" else 0) for key in call_counts(spies)
    }

    # 不改变原始输入；模型收到的是未改写的原始输入。
    assert result.original_input == original_input
    assert result.keyword == KEYWORD
    assert result.marketplace == SITE
    assert len(llm.calls) == 1
    assert original_input in llm.calls[0]

    # 不泄露异常原文、密钥、堆栈或提示词。
    rendered = f"{result!s} {result!r} {payload!r}"
    assert secret_marker not in rendered
    assert "RuntimeError" not in rendered
    assert "Traceback" not in rendered
    assert "<user_question>" not in rendered


def test_acc102_competitor_exception_from_fr001_intent_result_degrades():
    spies = make_spies(
        competitor=ToolSpy("competitor", error=RuntimeError("competitor down"))
    )
    llm = RecordingLLM(response="通用问答回答")
    original_input = "对比宠物饮水机竞品"

    result = route_request(
        intent_result(Intent.COMPETITOR, keyword=KEYWORD, marketplace=SITE),
        raw_input=original_input,
        llm=llm,
        tools=spies,
    )

    assert result.route is RouteKind.QNA
    assert result.intent == "competitor"
    assert result.degraded is True
    assert result.degradation_reason == "competitor 工具失败已降级"
    assert result.original_input == original_input
    assert result.keyword == KEYWORD
    assert result.marketplace == SITE
    assert result.data is None
    assert result.answer.text == "通用问答回答"
    assert "competitor 工具失败已降级" in result.text
    assert call_counts(spies) == {
        key: (1 if key == "competitor" else 0) for key in call_counts(spies)
    }


def test_acc102_unmapped_intent_tool_x_degrades_and_preserves_original_input():
    spies = make_spies()
    llm = RecordingLLM(response="工具 X 暂无对应工具，这里是通用问答回答")
    original_input = "帮我看下工具 X 的选品结果"

    result = route_request(
        RouteRequest(
            intent="tool_x",
            keyword="原始关键词",
            marketplace=SITE,
            additional_params={"foo": "bar"},
            original_input=original_input,
        ),
        llm=llm,
        tools=spies,
    )

    assert result.route is RouteKind.QNA
    assert result.intent == "tool_x"
    assert result.tool is None
    assert result.degraded is True
    assert result.degradation_reason == "tool_x 无对应工具已降级"
    assert result.degradation_marker == "tool_x 无对应工具已降级"
    assert result.data is None
    assert result.answer is not None
    assert result.answer.text == "工具 X 暂无对应工具，这里是通用问答回答"
    assert "tool_x 无对应工具已降级" in result.text

    # 保留原始输入与原始附加参数，不改变任何字段。
    assert result.original_input == original_input
    assert result.keyword == "原始关键词"
    assert result.additional_params == {"foo": "bar"}
    assert len(llm.calls) == 1
    assert original_input in llm.calls[0]

    # 未调用任何单工具。
    assert call_counts(spies) == {key: 0 for key in call_counts(spies)}


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("internal error"),
        ValueError("bad value"),
        TypeError("unexpected keyword"),
        KeyError("missing key"),
    ],
)
def test_tool_exceptions_of_various_types_all_degrade_with_fixed_marker(error):
    spies = make_spies(competitor=ToolSpy("competitor", error=error))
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
    assert "internal error" not in repr(result.to_dict())
    assert "bad value" not in repr(result.to_dict())


def test_empty_tool_structure_is_normal_result_not_degraded():
    llm = RecordingLLM(response="不应被调用")

    market_result = route_request(
        RouteRequest(
            intent="market_overview",
            keyword=KEYWORD,
            marketplace=SITE,
            additional_params={"sample": market_empty_sample()},
        ),
        llm=llm,
    )

    assert market_result.route is RouteKind.SINGLE_TOOL
    assert market_result.tool == "market_overview"
    assert market_result.degraded is False
    assert market_result.degradation_reason is None
    assert isinstance(market_result.data, Mapping)
    assert market_result.data["empty"] is True
    assert market_result.data["available"] is False
    assert market_result.data["confidence"] == "Low"
    assert market_result.answer is None
    assert market_result.text is None
    assert llm.calls == []

    # 供应商无匹配时返回空列表 + Low，同样不触发降级。
    supplier_result = route_request(
        RouteRequest(
            intent="supplier",
            keyword="不存在的产品",
            marketplace=SITE,
            original_input="帮我找不存在的产品的供应商",
        ),
        llm=llm,
    )
    assert supplier_result.route is RouteKind.SINGLE_TOOL
    assert supplier_result.tool == "supplier"
    assert supplier_result.degraded is False
    assert supplier_result.data["empty"] is True
    assert supplier_result.data["confidence"] == "Low"
    assert supplier_result.data["suppliers"] == ()
    assert llm.calls == []


def test_qna_intent_uses_general_answer_without_degradation_or_tools():
    spies = make_spies()
    llm = RecordingLLM(response="选品时先看需求与竞争")
    question = "宠物饮水机行业前景怎么看"

    result = route_request(
        RouteRequest(intent="qna", keyword=question, original_input=question),
        llm=llm,
        tools=spies,
    )

    assert result.route is RouteKind.QNA
    assert result.intent == "qna"
    assert result.degraded is False
    assert result.degradation_reason is None
    assert result.degradation_marker is None
    assert result.data is None
    assert result.answer is not None
    assert result.answer.available is True
    assert result.answer.text == "选品时先看需求与竞争"
    assert result.text == "选品时先看需求与竞争"
    assert result.original_input == question
    assert len(llm.calls) == 1
    assert question in llm.calls[0]
    assert call_counts(spies) == {key: 0 for key in call_counts(spies)}


def test_degraded_qna_without_llm_keeps_marker_and_unavailable_notice():
    spies = make_spies(
        competitor=ToolSpy("competitor", error=RuntimeError("boom"))
    )

    result = route_request(
        RouteRequest(
            intent="competitor",
            keyword=KEYWORD,
            marketplace=SITE,
            original_input="竞品分析",
        ),
        llm=None,
        tools=spies,
    )

    assert result.route is RouteKind.QNA
    assert result.degraded is True
    assert result.degradation_reason == "competitor 工具失败已降级"
    assert result.answer is not None
    assert result.answer.available is False
    assert result.answer.text == "问答服务暂不可用"
    assert "competitor 工具失败已降级" in result.text
    assert "问答服务暂不可用" in result.text
