"""T-402 / FR-071 合计请求阻断（ACC-406）。

归因窗口或币种缺失的记录请求合计 ACOS 时，返回阻断原因与
「补齐归因窗口后按 FR-059 分组」替代建议，不输出 ACOS 数值。
先于实现编写，首轮预期失败。
"""

from datetime import date, timezone
from decimal import Decimal

import pytest

from access.scope import PermissionDenied
from ads.metrics import AdScope
from ads.proposals import (
    MISSING_ATTRIBUTION_ALTERNATIVE,
    AggregateRequest,
    ProposalInputError,
    evaluate_aggregate_request,
)
from proposal_support import make_fact, reader


# ---------------------------------------------------------------------------
# ACC-406　归因窗口缺失请求合计 ACOS → 阻断原因、替代建议、不输出数值
# ---------------------------------------------------------------------------


def test_acc406_missing_attribution_window_blocks_acos_and_gives_alternative():
    request = AggregateRequest(
        records=[make_fact(window=None, fact_id="no-window")],
        metric="acos",
    )
    decision = evaluate_aggregate_request(request, actor=reader())

    assert decision.blocked is True
    assert decision.metric == "acos"
    assert decision.reason is not None
    assert "归因窗口" in decision.reason
    assert "阻断" in decision.reason
    assert decision.alternative is not None
    assert MISSING_ATTRIBUTION_ALTERNATIVE == "补齐归因窗口后按 FR-059 分组"
    assert MISSING_ATTRIBUTION_ALTERNATIVE in decision.alternative
    assert decision.value is None
    assert decision.display is None
    assert decision.reasons


def test_missing_currency_blocks_aggregate_and_keeps_value_empty():
    request = AggregateRequest(
        records=[make_fact(currency=None, fact_id="no-currency")],
        metric="acos",
    )
    decision = evaluate_aggregate_request(request, actor=reader())

    assert decision.blocked is True
    assert "币种" in decision.reason
    assert "补齐币种后按 FR-059 分组" in decision.alternative
    assert decision.value is None
    assert decision.display is None


def test_unsupported_window_is_treated_as_missing_and_blocked():
    decision = evaluate_aggregate_request(
        AggregateRequest(records=[make_fact(window=30)], metric="acos"),
        actor=reader(),
    )
    assert decision.blocked is True
    assert "归因窗口" in decision.reason
    assert "7" in decision.reason and "14" in decision.reason
    assert decision.value is None


def test_missing_window_and_currency_together_list_both_reasons():
    decision = evaluate_aggregate_request(
        AggregateRequest(records=[make_fact(window=None, currency=None)], metric="acos"),
        actor=reader(),
    )
    assert decision.blocked is True
    assert "归因窗口" in decision.reason
    assert "币种" in decision.reason
    assert MISSING_ATTRIBUTION_ALTERNATIVE in decision.alternative
    assert decision.value is None


# ---------------------------------------------------------------------------
# 合规合计与不可聚合边界
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("day,tz,mature", [
    (5, timezone.utc, False), (14, timezone.utc, True), (14, None, None),
])
def test_aggregate_retains_attribution_context(day, tz, mature):
    cutoff = date(2026, 10, day)
    scope = AdScope("shop", "US", date(2026, 9, 1), date(2026, 9, 30), tz)
    fact = make_fact(window=14, business_date=date(2026, 9, 30))
    decision = evaluate_aggregate_request(
        AggregateRequest([fact], scope=scope, observation_cutoff=cutoff), actor=reader()
    )
    assert decision.value == Decimal("0.125")
    assert decision.observation_cutoff == cutoff
    assert decision.attribution_mature is mature
    payload = decision.to_dict()
    assert payload["observation_cutoff"] == cutoff.isoformat()
    assert payload["attribution_mature"] is mature
    assert ("暂估" in "".join(payload["notes"])) == (mature is not True)


def test_scoped_aggregate_never_silently_includes_or_drops_outside_dates():
    cutoff = date(2026, 10, 5)
    scope = AdScope("shop", "US", date(2026, 9, 1), date(2026, 9, 30), timezone.utc)
    records = [make_fact(), make_fact(business_date=date(2026, 10, 1))]
    result = evaluate_aggregate_request(
        AggregateRequest(records, scope=scope, observation_cutoff=cutoff), actor=reader()
    )
    assert result.blocked and result.value is None and "范围" in result.reason
    assert result.observation_cutoff == cutoff


def test_grouped_aggregate_preserves_all_distinct_blocking_reasons():
    cutoff = date(2026, 10, 5)
    scope = AdScope("shop", "US", date(2026, 9, 1), date(2026, 9, 30), timezone.utc)
    records = [make_fact(business_date=None), make_fact(campaign=None), make_fact(campaign=None)]
    result = evaluate_aggregate_request(
        AggregateRequest(records, scope=scope, observation_cutoff=cutoff), actor=reader()
    )
    assert result.blocked and result.value is None and result.observation_cutoff == cutoff
    assert "缺业务日期" in result.reason and "缺少活动" in result.reason
    assert len(result.reasons) == 2
    assert "业务日期" in result.alternative and "活动" in result.alternative


def test_blocked_aggregate_retains_supplied_cutoff():
    cutoff = date(2026, 10, 5)
    scope = AdScope("shop", "US", date(2026, 9, 1), date(2026, 9, 30), timezone.utc)
    result = evaluate_aggregate_request(
        AggregateRequest([make_fact(window=None)], scope=scope, observation_cutoff=cutoff),
        actor=reader(),
    )
    assert result.blocked and result.value is None
    assert result.observation_cutoff == cutoff


def test_unscoped_aggregate_cannot_claim_maturity():
    result = evaluate_aggregate_request(AggregateRequest([make_fact()]), actor=reader())
    assert result.attribution_mature is None
    assert "暂估" in "".join(result.notes)


def test_valid_same_group_records_return_weighted_acos():
    decision = evaluate_aggregate_request(
        AggregateRequest(
            records=[
                make_fact(
                    impressions=10000, clicks=200, orders=20,
                    spend_cents=10000, sales_cents=80000,
                )
            ],
            metric="acos",
        ),
        actor=reader(),
    )
    assert decision.blocked is False
    assert decision.reason is None
    assert decision.alternative is None
    assert decision.value == Decimal("0.125")
    assert decision.display == "12.50%"


def test_three_same_group_rows_are_summed_before_divided():
    decision = evaluate_aggregate_request(
        AggregateRequest(
            records=[
                make_fact(spend_cents=100, sales_cents=800),
                make_fact(spend_cents=25, sales_cents=50),
            ],
            metric="acos",
        ),
        actor=reader(),
    )
    assert decision.blocked is False
    assert decision.display == "14.71%"


def test_mixed_currencies_are_blocked_instead_of_merged():
    decision = evaluate_aggregate_request(
        AggregateRequest(
            records=[
                make_fact(currency="USD", window=7, spend_cents=10000),
                make_fact(currency="CNY", window=7, spend_cents=700),
            ],
            metric="acos",
        ),
        actor=reader(),
    )
    assert decision.blocked is True
    assert "币种" in decision.reason
    assert "FR-059" in decision.alternative
    assert decision.value is None


def test_mixed_attribution_windows_are_blocked_instead_of_merged():
    decision = evaluate_aggregate_request(
        AggregateRequest(
            records=[
                make_fact(window=7, spend_cents=10000),
                make_fact(window=14, spend_cents=2500),
            ],
            metric="acos",
        ),
        actor=reader(),
    )
    assert decision.blocked is True
    assert "归因窗口" in decision.reason
    assert decision.value is None


def test_missing_campaign_is_blocked_by_fr059_required_dimension():
    decision = evaluate_aggregate_request(
        AggregateRequest(records=[make_fact(campaign=None)], metric="acos"),
        actor=reader(),
    )
    assert decision.blocked is True
    assert "活动" in decision.reason
    assert decision.value is None


def test_empty_records_are_blocked_with_reason():
    decision = evaluate_aggregate_request(
        AggregateRequest(records=[], metric="acos"),
        actor=reader(),
    )
    assert decision.blocked is True
    assert decision.reason
    assert decision.value is None


def test_negative_metric_values_are_rejected_as_blocked():
    decision = evaluate_aggregate_request(
        AggregateRequest(records=[make_fact(spend_cents=-1)], metric="acos"),
        actor=reader(),
    )
    assert decision.blocked is True
    assert decision.reason
    assert decision.value is None


def test_unsupported_metric_name_is_input_error():
    with pytest.raises(ProposalInputError) as excinfo:
        evaluate_aggregate_request(
            AggregateRequest(records=[make_fact()], metric="unknown"),
            actor=reader(),
        )
    assert "指标" in str(excinfo.value)


def test_self_reported_role_cannot_request_aggregate():
    forged = {"role": "ads_manager", "identity_id": "forged"}
    with pytest.raises(PermissionDenied):
        evaluate_aggregate_request(
            AggregateRequest(records=[make_fact()], metric="acos"),
            actor=forged,
        )
