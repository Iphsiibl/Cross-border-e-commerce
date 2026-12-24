"""T-402 / FR-071 低样本拒绝断言（ACC-404）。

点击不足 30、归因订单不足 3、归因窗口未成熟任一成立即不下统计结论：
搜索词请求「断言无效」被拒绝并说明样本不足，替代建议为继续观察与
预算上限且注明「风险约束，非统计结论」。点击 30 且订单 3 时不再以
样本不足拒绝。先于实现编写，首轮预期失败。
"""

import pytest

from access.scope import PermissionDenied
from ads.proposals import (
    LOW_SAMPLE_NOTE,
    MIN_ATTRIBUTED_ORDERS,
    MIN_CLICKS,
    ProposalInputError,
    SampleInfo,
    SearchTermClaimRequest,
    evaluate_search_term_claim,
)
from proposal_support import reader


def _claim(clicks, orders, mature):
    return SearchTermClaimRequest(
        search_term="blue widget",
        claim="断言无效",
        sample=SampleInfo(clicks=clicks, attributed_orders=orders, attribution_mature=mature),
    )


# ---------------------------------------------------------------------------
# ACC-404　点击 29 或归因订单 2 拒绝；点击 30 且订单 3 达到门槛
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("clicks", "orders", "mature"),
    [
        (29, 20, True),
        (30, 2, True),
        (29, 2, True),
        (100, 10, False),
        (100, 10, None),
        (0, 0, True),
    ],
)
def test_acc404_low_sample_or_immature_rejects_invalid_assertion(clicks, orders, mature):
    decision = evaluate_search_term_claim(_claim(clicks, orders, mature), actor=reader())

    assert decision.rejected is True
    assert decision.statistical_conclusion_allowed is False
    assert decision.reason is not None
    assert "样本不足" in decision.reason
    assert "断言无效" in decision.reason or "blue widget" in decision.reason

    assert decision.alternative is not None
    assert "继续观察" in decision.alternative
    assert "预算上限" in decision.alternative
    assert LOW_SAMPLE_NOTE == "风险约束，非统计结论"
    assert LOW_SAMPLE_NOTE in decision.alternative
    assert decision.risk_note == LOW_SAMPLE_NOTE


def test_acc404_click_threshold_30_and_orders_3_no_longer_rejected_as_low_sample():
    decision = evaluate_search_term_claim(_claim(30, 3, True), actor=reader())

    assert decision.rejected is False
    assert decision.statistical_conclusion_allowed is True
    assert decision.reason is None
    assert decision.alternative is None
    assert decision.risk_note is None


def test_threshold_boundaries_are_click_30_and_orders_3():
    assert MIN_CLICKS == 30
    assert MIN_ATTRIBUTED_ORDERS == 3
    assert evaluate_search_term_claim(_claim(29, 3, True), actor=reader()).rejected is True
    assert evaluate_search_term_claim(_claim(30, 2, True), actor=reader()).rejected is True
    assert evaluate_search_term_claim(_claim(31, 4, True), actor=reader()).rejected is False


def test_immature_reason_mentions_attribution_window():
    reduced = evaluate_search_term_claim(_claim(100, 10, False), actor=reader())
    assert "归因窗口" in reduced.reason
    assert "未成熟" in reduced.reason

    unknown = evaluate_search_term_claim(_claim(100, 10, None), actor=reader())
    assert "归因窗口" in unknown.reason
    assert "未知" in unknown.reason


def test_default_claim_is_assert_invalid():
    request = SearchTermClaimRequest(
        search_term="blue widget",
        sample=SampleInfo(clicks=29, attributed_orders=20, attribution_mature=True),
    )
    assert request.claim == "断言无效"
    assert evaluate_search_term_claim(request, actor=reader()).rejected is True


# ---------------------------------------------------------------------------
# 输入校验与身份
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["search_term", "claim"])
def test_blank_search_term_or_claim_is_input_error(field):
    request = SearchTermClaimRequest(
        search_term="blue widget",
        sample=SampleInfo(clicks=30, attributed_orders=3, attribution_mature=True),
    )
    if field == "search_term":
        object.__setattr__(request, "search_term", "   ")
    else:
        object.__setattr__(request, "claim", " ")
    with pytest.raises(ProposalInputError):
        evaluate_search_term_claim(request, actor=reader())


@pytest.mark.parametrize(
    ("clicks", "orders"),
    [(-1, 3), (30, -1), (True, 3), (30, False), (30.5, 3), (30, "3")],
)
def test_invalid_sample_counts_rejected(clicks, orders):
    with pytest.raises(ProposalInputError) as excinfo:
        evaluate_search_term_claim(
            _claim(clicks, orders, True),
            actor=reader(),
        )
    assert "样本" in str(excinfo.value) or "点击" in str(excinfo.value) or "订单" in str(excinfo.value)


def test_invalid_maturity_type_is_input_error():
    with pytest.raises(ProposalInputError):
        evaluate_search_term_claim(_claim(30, 3, "yes"), actor=reader())


def test_self_reported_role_cannot_request_search_term_claim():
    with pytest.raises(PermissionDenied):
        evaluate_search_term_claim(
            _claim(29, 2, True),
            actor={"role": "ads_manager", "identity_id": "forged"},
        )
