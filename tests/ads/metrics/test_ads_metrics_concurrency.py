"""T-401 并发、只读与不可变性（FR-057～059 只读；Q-035 按共享状态口径）。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from datetime import date, timezone
from decimal import Decimal

import pytest

from ads.metrics import AdFact, aggregate_facts, compute_funnel, group_facts
from ads.metrics.grouping import AdScope

SCOPE = AdScope("shop", "US", date(2026, 9, 1), date(2026, 10, 5), timezone.utc)


def _fact(**overrides):
    values = dict(
        impressions=10000,
        clicks=200,
        attributed_orders=20,
        spend_cents=10000,
        attributed_sales_cents=80000,
        currency="USD",
        attribution_window_days=7,
        campaign_id="camp-a",
        store_id="shop", site_id="US",
        business_date=date(2026, 9, 20),
    )
    values.update(overrides)
    return AdFact(**values)


def test_ad_fact_is_immutable():
    fact = _fact()
    with pytest.raises(FrozenInstanceError):
        fact.clicks = 1


def test_concurrent_compute_funnel_is_deterministic_and_read_only():
    def run(_: int):
        result = compute_funnel(10000, 200, 20, 10000, 80000)
        return (
            result.ctr,
            result.cpc,
            result.cvr,
            result.acos,
            result.roas,
            result.null_flag,
            tuple(sorted(result.display.items())),
        )

    reference = run(0)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(40)))
    assert outcomes == [reference] * 40
    assert reference[0] == Decimal("0.02")


def test_concurrent_aggregate_and_group_do_not_share_state():
    mixed = [
        _fact(currency="USD", attribution_window_days=7, spend_cents=100, attributed_sales_cents=800),
        _fact(currency="USD", attribution_window_days=7, spend_cents=25, attributed_sales_cents=50),
    ]
    grouped_records = [
        _fact(currency="USD", attribution_window_days=7, spend_cents=10000, attributed_sales_cents=80000),
        _fact(currency="USD", attribution_window_days=14, spend_cents=2500, attributed_sales_cents=5000),
        _fact(currency="CNY", attribution_window_days=7, spend_cents=700, attributed_sales_cents=1400),
        _fact(currency=None, attribution_window_days=7, spend_cents=500, attributed_sales_cents=1000),
    ]
    snapshot = list(grouped_records)

    def run(_: int):
        aggregate = aggregate_facts(mixed)
        grouped = group_facts(grouped_records, scope=SCOPE, observation_cutoff=date(2026, 10, 5))
        return (
            aggregate.total.display["acos"],
            aggregate.row_mean.display["acos"],
            tuple(
                (g.currency, g.attribution_window_days, g.aggregate.totals.spend_cents)
                for g in grouped.groups
            ),
            len(grouped.blocked),
            grouped.blocked[0].reason,
        )

    reference = run(0)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(24)))
    assert outcomes == [reference] * 24
    assert reference[0] == "14.71%"
    assert reference[1] == "31.25%"
    assert reference[2] == (
        ("CNY", 7, 700),
        ("USD", 7, 10000),
        ("USD", 14, 2500),
    )
    assert grouped_records == snapshot
