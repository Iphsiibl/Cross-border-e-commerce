"""T-401 / FR-058 加权聚合与行均值区隔（ACC-034、ACC-402）。

合计指标先汇总金额再相除；各行比率算术平均值作为错误示例明确区隔，
并输出与逐行比率平均值的差值。所有测试基于先于实现编写的失败断言。
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal
import json

import pytest

from ads.metrics import (
    AdFact,
    InvalidMetricInput,
    NotComparableError,
    aggregate_facts,
    compute_funnel,
)


def _fact(
    *,
    spend_cents: int,
    sales_cents: int,
    impressions: int = 10000,
    clicks: int = 200,
    orders: int = 20,
    currency: str | None = "USD",
    window: int | None = 7,
    campaign: str | None = "camp-a",
    business_date=date(2026, 9, 20),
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
    )


# ---------------------------------------------------------------------------
# ACC-034　两行同窗 USD：花费 100/800 与 25/50 → 合计 ACOS 14.71%，
#          行均值示例 31.25% 并标注为错误做法
# ---------------------------------------------------------------------------


def test_acc034_weighted_total_acos_is_14_71_not_row_mean_31_25():
    result = aggregate_facts(
        [
            _fact(spend_cents=100, sales_cents=800),
            _fact(spend_cents=25, sales_cents=50),
        ]
    )
    assert result.totals.spend_cents == 125
    assert result.totals.attributed_sales_cents == 850
    assert result.total.display["acos"] == "14.71%"
    assert result.row_mean.acos == Decimal("0.3125")
    assert result.row_mean.display["acos"] == "31.25%"
    assert result.row_mean_is_wrong is True
    assert "错误做法" in result.row_mean_note
    assert "算术平均" in result.row_mean_note
    assert result.total.display["acos"] != result.row_mean.display["acos"]


def test_acc034_lines_include_acos_difference_and_wrong_mean():
    result = aggregate_facts(
        [
            _fact(spend_cents=100, sales_cents=800),
            _fact(spend_cents=25, sales_cents=50),
        ]
    )
    line = next(item for item in result.lines if item.metric == "acos")
    assert line.aggregate == result.total.acos
    assert line.row_mean == result.row_mean.acos
    assert line.difference is not None
    assert abs(line.difference - (line.aggregate - line.row_mean)) <= Decimal("1e-20")
    assert line.row_mean_is_wrong is True


def test_acc402_row_mean_and_difference_use_ratios_before_rounding():
    result = aggregate_facts(
        [_fact(spend_cents=3, sales_cents=1), _fact(spend_cents=300, sales_cents=203)]
    )
    line = next(line for line in result.lines if line.metric == "roas")
    assert result.total.display["roas"] == "0.67"
    assert line.row_mean == Decimal("0.505")
    assert result.row_mean.display["roas"] == "0.51"
    assert Decimal("0.16826732673267326") < line.difference < Decimal("0.16826732673267327")


@pytest.mark.parametrize(
    ("field", "other", "label"),
    [
        ("store_id", "shop ", "店铺"),
        ("site_id", "US ", "站点"),
        ("campaign_id", "camp-a ", "活动"),
    ],
)
def test_aggregate_keeps_opaque_identifiers_distinct(field, other, label):
    first = _fact(spend_cents=100, sales_cents=500)
    second = replace(first, **{field: other})
    with pytest.raises(NotComparableError, match=label):
        aggregate_facts([first, second])


# ---------------------------------------------------------------------------
# ACC-402　三行事实：合计 CTR、CVR、ACOS、ROAS 等于先汇总再相除的结果，
#          与逐行比率平均值的差值随行一并输出
# ---------------------------------------------------------------------------


def _three_rows():
    return [
        _fact(
            impressions=10000, clicks=200, orders=20,
            spend_cents=10000, sales_cents=80000,
        ),
        _fact(
            impressions=4000, clicks=200, orders=10,
            spend_cents=3000, sales_cents=10000,
        ),
        _fact(
            impressions=1000, clicks=10, orders=1,
            spend_cents=1000, sales_cents=2000,
        ),
    ]


def test_acc402_weighted_totals_equal_sum_then_divide():
    facts = _three_rows()
    result = aggregate_facts(facts)
    expected = compute_funnel(
        impressions=15000,
        clicks=410,
        attributed_orders=31,
        spend_cents=14000,
        attributed_sales_cents=92000,
    )
    for name in ("ctr", "cpc", "cvr", "acos", "roas"):
        assert getattr(result.total, name) == getattr(expected, name)
    assert result.totals.impressions == 15000
    assert result.totals.clicks == 410
    assert result.totals.attributed_orders == 31
    assert result.totals.spend_cents == 14000
    assert result.totals.attributed_sales_cents == 92000


def test_acc402_row_metrics_and_deltas_against_row_mean_are_output():
    facts = _three_rows()
    result = aggregate_facts(facts)
    assert len(result.rows) == len(facts)
    for row, fact in zip(result.rows, facts):
        expected_row = compute_funnel(
            impressions=fact.impressions,
            clicks=fact.clicks,
            attributed_orders=fact.attributed_orders,
            spend_cents=fact.spend_cents,
            attributed_sales_cents=fact.attributed_sales_cents,
        )
        for name in ("ctr", "cpc", "cvr", "acos", "roas"):
            assert getattr(row, name) == getattr(expected_row, name)

    for metric in ("ctr", "cvr", "acos", "roas"):
        line = next(item for item in result.lines if item.metric == metric)
        assert line.aggregate == getattr(result.total, metric)
        assert line.row_mean == getattr(result.row_mean, metric)
        assert line.row_mean_is_wrong is True
        assert line.difference is not None
        assert line.aggregate != line.row_mean
        assert abs(line.difference - (line.aggregate - line.row_mean)) <= Decimal("1e-20")


def test_acc402_json_serializable_summary_keeps_display_labels():
    result = aggregate_facts(_three_rows())
    payload = result.to_dict()
    encoded = json.dumps(payload, allow_nan=False)
    decoded = json.loads(encoded)
    assert decoded["row_mean_is_wrong"] is True
    assert "错误做法" in decoded["row_mean_note"]
    assert decoded["total"]["acos"] == "15.22%"
    assert decoded["row_mean"]["acos"] == "30.83%"
    metric_names = {line["metric"] for line in decoded["lines"]}
    assert {"ctr", "cvr", "acos", "roas"} <= metric_names


# ---------------------------------------------------------------------------
# 边界与错误：分母为 0 按 FR-057 返回 null；无共同币种/窗口/活动不能聚合
# ---------------------------------------------------------------------------


def test_total_denominator_zero_returns_null_by_fr057():
    facts = [
        _fact(spend_cents=10000, sales_cents=0),
        _fact(spend_cents=2500, sales_cents=0),
    ]
    result = aggregate_facts(facts)
    assert result.total.acos is None
    assert result.total.roas is None
    assert result.total.null_flag is True
    assert result.total.display["acos"] is None
    acos_line = next(item for item in result.lines if item.metric == "acos")
    assert acos_line.aggregate is None
    assert acos_line.row_mean is None
    assert acos_line.difference is None


def test_row_mean_is_null_if_any_row_ratio_is_null():
    facts = [
        _fact(spend_cents=10000, sales_cents=80000),
        _fact(spend_cents=2500, sales_cents=0),
    ]
    result = aggregate_facts(facts)
    assert result.total.acos == Decimal("0.15625")
    assert result.row_mean.acos is None
    acos_line = next(item for item in result.lines if item.metric == "acos")
    assert acos_line.difference is None


@pytest.mark.parametrize(
    ("changes", "keyword"),
    [
        ({"currency": "CNY"}, "币种"),
        ({"window": 14}, "归因窗口"),
        ({"campaign": "camp-b"}, "活动"),
        ({"currency": None}, "币种"),
        ({"window": None}, "归因窗口"),
        ({"window": 30}, "归因窗口"),
        ({"campaign": None}, "活动"),
    ],
)
def test_cannot_aggregate_without_common_currency_window_campaign(changes, keyword):
    kwargs = {"window": 7, "currency": "USD", "campaign": "camp-a"}
    kwargs.update(changes)
    facts = [
        _fact(spend_cents=10000, sales_cents=80000),
        _fact(spend_cents=2500, sales_cents=5000, **kwargs),
    ]
    with pytest.raises(NotComparableError) as excinfo:
        aggregate_facts(facts)
    assert keyword in str(excinfo.value)


def test_empty_facts_rejected():
    with pytest.raises(InvalidMetricInput) as excinfo:
        aggregate_facts([])
    assert "至少" in str(excinfo.value)


def test_negative_or_invalid_fact_metrics_rejected():
    bad = _fact(spend_cents=-1, sales_cents=800)
    with pytest.raises(InvalidMetricInput) as excinfo:
        aggregate_facts([bad])
    assert "输入非法" in str(excinfo.value)
    assert "花费" in str(excinfo.value)
