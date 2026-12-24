"""T-401 / FR-059 归因窗口与币种分组（ACC-035、ACC-403）。

先按币种、活动、归因窗分组再聚合；缺必要维度阻断并输出原因与观察截点；
同一活动不同窗口分开且不输出跨组合计；归因未成熟时输出标记与观察截点，
不下统计结论。先于实现编写，预期首轮失败。
"""

from datetime import date, datetime, timezone, timedelta

import pytest

from ads.metrics import AdFact, InvalidMetricInput, group_facts
from ads.metrics.grouping import AdScope

SCOPE = AdScope("shop", "US", date(2026, 9, 1), date(2026, 10, 5), timezone.utc)


def _fact(
    *,
    currency: str | None = "USD",
    window: int | None = 7,
    campaign: str | None = "camp-a",
    spend_cents: int = 10000,
    sales_cents: int = 80000,
    impressions: int = 10000,
    clicks: int = 200,
    orders: int = 20,
    business_date: date | None = date(2026, 9, 20),
    fact_id: str | None = None,
) -> AdFact:
    return AdFact(
        impressions=impressions,
        clicks=clicks,
        attributed_orders=orders,
        spend_cents=spend_cents,
        attributed_sales_cents=sales_cents,
        currency=currency,
        attribution_window_days=window,
        campaign_id=campaign,
        store_id="shop", site_id="US",
        business_date=business_date,
        fact_id=fact_id,
    )


# ---------------------------------------------------------------------------
# ACC-035　7 天 USD、14 天 USD、7 天 CNY 输出三个分组互不合并；
#          删除某记录的归因窗口与另一记录的币种，两条被阻断并输出原因与观察截点
# ---------------------------------------------------------------------------


def test_acc035_three_groups_by_currency_campaign_window_are_not_merged():
    cutoff = date(2026, 10, 5)
    records = [
        _fact(currency="USD", window=7, spend_cents=10000, sales_cents=80000),
        _fact(currency="USD", window=14, spend_cents=2500, sales_cents=5000),
        _fact(currency="CNY", window=7, spend_cents=700, sales_cents=1400),
    ]
    result = group_facts(records, scope=SCOPE, observation_cutoff=cutoff)
    assert result.observation_cutoff == cutoff
    assert len(result.groups) == 3
    keys = {(g.currency, g.attribution_window_days) for g in result.groups}
    assert keys == {("USD", 7), ("USD", 14), ("CNY", 7)}
    assert all(g.campaign_id == "camp-a" for g in result.groups)
    # 各组只包含自己的记录，未把不同币种或窗口相加。
    spends = {g.aggregate.totals.spend_cents for g in result.groups}
    assert spends == {10000, 2500, 700}
    assert result.blocked == ()


def test_acc035_split_campaigns_even_when_currency_and_window_match():
    cutoff = date(2026, 10, 5)
    result = group_facts(
        [
            _fact(campaign="camp-a", spend_cents=10000, sales_cents=80000),
            _fact(campaign="camp-b", spend_cents=2500, sales_cents=5000),
        ],
        scope=SCOPE, observation_cutoff=cutoff,
    )
    assert {(g.campaign_id, g.aggregate.totals.spend_cents) for g in result.groups} == {
        ("camp-a", 10000),
        ("camp-b", 2500),
    }


def test_acc035_missing_window_and_missing_currency_are_blocked_with_reason_and_cutoff():
    cutoff = date(2026, 10, 5)
    records = [
        _fact(fact_id="ok", spend_cents=10000, sales_cents=80000),
        _fact(fact_id="no-window", window=None, spend_cents=2500, sales_cents=5000),
        _fact(fact_id="no-currency", currency=None, spend_cents=700, sales_cents=1400),
    ]
    result = group_facts(records, scope=SCOPE, observation_cutoff=cutoff)
    assert len(result.groups) == 1
    assert result.groups[0].aggregate.totals.spend_cents == 10000
    assert len(result.blocked) == 2
    by_id = {item.fact.fact_id: item for item in result.blocked}
    assert "归因窗口" in by_id["no-window"].reason
    assert "币种" in by_id["no-currency"].reason
    assert by_id["no-window"].observation_cutoff == cutoff
    assert by_id["no-currency"].observation_cutoff == cutoff
    assert result.observation_cutoff == cutoff
    assert {item.index for item in result.blocked} == {1, 2}


def test_unsupported_window_and_blank_currency_or_campaign_are_blocked():
    cutoff = date(2026, 10, 5)
    records = [
        _fact(fact_id="bad-window", window=30),
        _fact(fact_id="blank-currency", currency="   "),
        _fact(fact_id="blank-campaign", campaign=""),
        _fact(fact_id="multiple", currency=None, window=None, campaign=None),
    ]
    result = group_facts(records, scope=SCOPE, observation_cutoff=cutoff)
    assert result.groups == ()
    assert len(result.blocked) == 4
    by_id = {item.fact.fact_id: item for item in result.blocked}
    assert "归因窗口" in by_id["bad-window"].reason
    assert "7" in by_id["bad-window"].reason and "14" in by_id["bad-window"].reason
    assert "币种" in by_id["blank-currency"].reason
    assert "活动" in by_id["blank-campaign"].reason
    assert len(by_id["multiple"].reasons) == 3


def test_same_group_rows_are_weighted_not_arithmetic_mean():
    cutoff = date(2026, 10, 5)
    result = group_facts(
        [
            _fact(spend_cents=100, sales_cents=800),
            _fact(spend_cents=25, sales_cents=50),
        ],
        scope=SCOPE, observation_cutoff=cutoff,
    )
    assert len(result.groups) == 1
    group = result.groups[0]
    assert group.aggregate.total.display["acos"] == "14.71%"
    assert group.aggregate.row_mean.display["acos"] == "31.25%"
    assert group.aggregate.row_mean_is_wrong is True


# ---------------------------------------------------------------------------
# ACC-403　同一活动 7 天与 14 天各一条 → 两个分组且不出现合计值；
#          业务日期 2026-09-30、观察截点 2026-10-05、14 天 → 归因未成熟标记与
#          观察截点，不下统计结论
# ---------------------------------------------------------------------------


def test_acc403_same_campaign_windows_stay_separate_without_grand_total():
    cutoff = date(2026, 10, 5)
    result = group_facts(
        [
            _fact(
                window=7, spend_cents=10000, sales_cents=80000,
                business_date=date(2026, 9, 30),
            ),
            _fact(
                window=14, spend_cents=2500, sales_cents=5000,
                business_date=date(2026, 9, 30),
            ),
        ],
        scope=SCOPE, observation_cutoff=cutoff,
    )
    assert len(result.groups) == 2
    assert {g.attribution_window_days for g in result.groups} == {7, 14}
    assert not hasattr(result, "total")
    assert {g.aggregate.totals.spend_cents for g in result.groups} == {10000, 2500}
    group_by_window = {g.attribution_window_days: g for g in result.groups}
    for group in result.groups:
        assert group.campaign_id == "camp-a"
    fourteen = group_by_window[14]
    assert fourteen.attribution_mature is False
    assert fourteen.maturity_flag == "归因未成熟"
    assert fourteen.observation_cutoff == cutoff
    assert fourteen.last_business_date == date(2026, 9, 30)
    assert fourteen.statistical_conclusion is None
    assert "归因未成熟" in " ".join(fourteen.notes)
    assert "不下统计结论" in " ".join(fourteen.notes)
    assert "2026-10-05" in " ".join(fourteen.notes)


def test_group_facts_keeps_campaign_identifiers_with_trailing_spaces_distinct():
    result = group_facts(
        [_fact(campaign="camp-a", sales_cents=100), _fact(campaign="camp-a ", sales_cents=500)],
        date(2026, 10, 5),
        scope=SCOPE,
    )

    assert {
        group.campaign_id: group.aggregate.totals.attributed_sales_cents for group in result.groups
    } == {"camp-a": 100, "camp-a ": 500}


@pytest.mark.parametrize(
    ("window", "cutoff", "expected_mature"),
    [
        (14, date(2026, 10, 13), False),
        (14, date(2026, 10, 14), True),
        (14, date(2026, 10, 15), True),
        (7, date(2026, 10, 6), False),
        (7, date(2026, 10, 7), True),
    ],
)
def test_maturity_boundary_cutoff_must_cover_full_window(window, cutoff, expected_mature):
    result = group_facts(
        [
            _fact(
                window=window,
                business_date=date(2026, 9, 30),
                spend_cents=10000,
                sales_cents=80000,
            )
        ],
        scope=SCOPE, observation_cutoff=cutoff,
    )
    group = result.groups[0]
    assert group.attribution_mature is expected_mature
    if expected_mature:
        assert group.maturity_flag is None
        assert group.statistical_conclusion is None
    else:
        assert group.maturity_flag == "归因未成熟"
        assert group.statistical_conclusion is None


def test_missing_business_date_keeps_maturity_unknown():
    cutoff = date(2026, 10, 5)
    result = group_facts(
        [_fact(business_date=None)],
        scope=SCOPE, observation_cutoff=cutoff,
    )
    assert not result.groups
    assert "成熟度未知" in result.blocked[0].reason
    assert result.blocked[0].observation_cutoff == cutoff


def test_group_uses_last_business_date_in_group_for_maturity():
    # 同组两行分别 09-20 与 09-30，截止 10-05 未覆盖 09-30 的完整 14 天窗。
    result = group_facts(
        [
            _fact(window=14, business_date=date(2026, 9, 20)),
            _fact(window=14, business_date=date(2026, 9, 30)),
        ],
        scope=SCOPE, observation_cutoff=date(2026, 10, 5),
    )
    group = result.groups[0]
    assert group.last_business_date == date(2026, 9, 30)
    assert group.attribution_mature is False


# ---------------------------------------------------------------------------
# 输入校验与边界
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_cutoff", [None, "2026-10-05", datetime(2026, 10, 5, 12, 0)])
def test_observation_cutoff_must_be_date(bad_cutoff):
    with pytest.raises(InvalidMetricInput) as excinfo:
        group_facts([_fact()], scope=SCOPE, observation_cutoff=bad_cutoff)
    assert "观察截点" in str(excinfo.value)


def test_invalid_business_date_type_rejected():
    bad = _fact()
    object.__setattr__(bad, "business_date", "2026-09-30")
    with pytest.raises(InvalidMetricInput) as excinfo:
        group_facts([bad], scope=SCOPE, observation_cutoff=date(2026, 10, 5))
    assert "业务日期" in str(excinfo.value)


def test_negative_metrics_in_group_rejected():
    record = _fact(spend_cents=10000, sales_cents=-1)
    with pytest.raises(InvalidMetricInput) as excinfo:
        group_facts([record], scope=SCOPE, observation_cutoff=date(2026, 10, 5))
    assert "输入非法" in str(excinfo.value)
    assert "归因销售" in str(excinfo.value)


def test_empty_records_returns_no_groups_and_no_blocked():
    cutoff = date(2026, 10, 5)
    result = group_facts([], scope=SCOPE, observation_cutoff=cutoff)
    assert result.groups == ()
    assert result.blocked == ()
    assert result.observation_cutoff == cutoff


def test_scope_and_maturity():
    from dataclasses import replace

    fact = _fact(window=14, business_date=date(2026, 9, 30))
    records = [fact, replace(fact, store_id="other"), replace(fact, site_id="CA"),
               replace(fact, business_date=date(2026, 8, 31))]
    result = group_facts(records, date(2026, 10, 13), scope=SCOPE)
    assert len(result.blocked) == 3
    assert "暂估" in "".join(result.groups[0].notes)
    assert group_facts([fact], date(2026, 10, 14), scope=SCOPE).groups[0].attribution_mature
    unknown = replace(SCOPE, site_timezone=None)
    assert group_facts([fact], date(2026, 10, 15), scope=unknown).groups[0].attribution_mature is None


def test_cutoff_limits_both_amounts_and_last_business_date():
    from dataclasses import replace

    cutoff = date(2026, 10, 5)
    scope = replace(SCOPE, end=date(2026, 10, 31))
    facts = [
        _fact(business_date=cutoff - timedelta(days=1), sales_cents=100),
        _fact(business_date=cutoff, sales_cents=200),
        _fact(business_date=cutoff + timedelta(days=1), sales_cents=900),
    ]
    result = group_facts(facts, cutoff, scope=scope)
    assert result.groups[0].aggregate.totals.attributed_sales_cents == 300
    assert result.groups[0].last_business_date == cutoff


@pytest.mark.parametrize("outside_sales", [999, -1])
def test_outside_store_does_not_expose_facts_or_interrupt_analysis(outside_sales):
    from dataclasses import asdict, replace

    visible = _fact(sales_cents=100)
    outside = replace(visible, store_id="other", fact_id="private-fact", attributed_sales_cents=outside_sales)
    unknown = replace(outside, store_id=None)
    result = group_facts([visible, outside, unknown], date(2026, 10, 5), scope=SCOPE)

    assert result.groups[0].aggregate.totals.attributed_sales_cents == 100
    assert {record.index for record in result.blocked} == {1, 2}
    for record in result.blocked:
        serialized = repr(asdict(record))
        assert "private-fact" not in serialized
        assert "attributed_sales_cents" not in serialized
