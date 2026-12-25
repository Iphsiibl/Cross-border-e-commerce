from functools import partial

import pytest

from research.intent import Intent
from research.tools import RouteKind, route_request
from tools_support import intent_result


@pytest.mark.parametrize("model", [False, True])
@pytest.mark.parametrize("intent,key", [
    ("category", "data_path"), ("competitor", "data_path"),
    ("review", "reviews_path"), ("review", "simulated_path"),
    ("supplier", "suppliers_path"), ("keyword", "suggestions_path"),
    ("keyword", "preset_path"),
])
def test_untrusted_sample_selection_degrades_before_call(intent, key, model):
    params = {key: "unauthorized.json"}
    request = (intent_result(Intent(intent), additional_params=params) if model
               else dict(intent=intent, keyword="sample", additional_params=params))
    calls = []
    result = route_request(request, raw_input="原始问题",
                           tools={intent: lambda **kw: calls.append(kw) or {}})
    assert calls == []
    assert result.degraded and result.route is RouteKind.QNA
    assert result.original_input == "原始问题"
    assert result.degradation_reason == f"{intent} 工具失败已降级"
    assert key not in result.additional_params


def test_trusted_offline_injection_and_normal_parameters():
    def category(*, node, depth, data_path):
        return dict(source=data_path, depth=depth, node=node)

    result = route_request(
        dict(intent="category", keyword="Home", additional_params={"depth": 2}),
        tools={"category": partial(category, data_path="approved.json")},
    )
    assert result.data == dict(source="approved.json", depth=2, node="Home")
