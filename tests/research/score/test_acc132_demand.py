"""T-207 / FR-012 需求维度原始指标计分（ACC-132）。"""

from decimal import Decimal

import pytest

from research.score import InvalidScoreInput, score_demand
from score_support import (
    KEYWORD,
    SITE,
    demand_observation,
    demand_sample,
)


def test_acc132_median_1800_scores_90():
    result = score_demand(
        demand_sample([800, 1200, 1800, 2200, 5000]),
        keyword=KEYWORD,
        site=SITE,
    )
    assert result.dimension == "demand"
    assert result.score == Decimal("90")
    assert result.raw_value == Decimal("1800")
    assert result.missing_reason is None
    assert result.available is True
    assert dict(result.details)["sample_size"] == 5


def test_acc132_duplicate_asin_does_not_increase_sample_or_shift_median():
    # 5 个唯一 ASIN 的中位数为 300 -> 60 分；重复的 3000 若被计入会把中位数推到 550 -> 70 分。
    observations = demand_sample([50, 100, 300, 800, 3000])
    observations.append(demand_observation("B00000004", 3000))  # 与第 5 个 ASIN 重复
    result = score_demand(observations, keyword=KEYWORD, site=SITE)
    assert result.raw_value == Decimal("300")
    assert result.score == Decimal("60")
    assert dict(result.details)["sample_size"] == 5
    assert dict(result.details)["duplicates_ignored"] >= 1


def test_acc132_duplicate_asin_keeps_first_valid_observation():
    observations = [
        demand_observation("B0DUP", 3000),
        demand_observation("B0DUP", 50),
        demand_observation("B01", 100),
        demand_observation("B02", 300),
        demand_observation("B03", 800),
        demand_observation("B04", 1500),
    ]
    result = score_demand(observations, keyword=KEYWORD, site=SITE)
    # 若后值覆盖会变成 [50,100,300,800,1500] 中位数 300；先值保留则 [3000,100,300,800,1500] 中位数 800。
    assert result.raw_value == Decimal("800")
    assert result.score == Decimal("80")


def test_acc132_only_4_unique_asins_after_dedupe_is_missing():
    observations = demand_sample([800, 1200, 1800, 2200])
    observations.append(demand_observation("B00000000", 5000))
    result = score_demand(observations, keyword=KEYWORD, site=SITE)
    assert result.score is None
    assert result.raw_value is None
    assert result.available is False
    assert "至少 5" in result.missing_reason
    assert dict(result.details)["sample_size"] == 4


@pytest.mark.parametrize(
    "median, expected",
    [
        ("3000", "100"),
        ("2999", "90"),
        ("1500", "90"),
        ("1499", "80"),
        ("800", "80"),
        ("799", "70"),
        ("500", "70"),
        ("499", "60"),
        ("300", "60"),
        ("299", "40"),
        ("100", "40"),
        ("99", "20"),
        ("50", "20"),
        ("49", "0"),
        ("0", "0"),
    ],
)
def test_acc132_each_lower_bound_and_one_less(median, expected):
    result = score_demand(
        demand_sample([median] * 5), keyword=KEYWORD, site=SITE
    )
    assert result.raw_value == Decimal(median)
    assert result.score == Decimal(expected)
    assert result.missing_reason is None


def test_acc132_filters_missing_negative_unknown_period_erp_and_other_scope():
    valid = demand_sample([800, 1200, 1800, 2200, 5000])
    noise = [
        demand_observation("B0X000001", None),
        demand_observation("B0X000002", -100),
        demand_observation("B0X000003", 99999, period="quarter"),
        demand_observation("B0X000004", 99999, period=None),
        demand_observation("B0X000005", 99999, source="erp"),
        demand_observation("B0X000006", 99999, site="UK"),
        demand_observation("B0X000007", 99999, keyword="其他关键词"),
    ]
    result = score_demand(valid + noise, keyword=KEYWORD, site=SITE)
    assert result.raw_value == Decimal("1800")
    assert result.score == Decimal("90")
    details = dict(result.details)
    assert details["sample_size"] == 5
    assert details["erp_ignored"] == 1


def test_acc132_excluded_entries_do_not_reach_minimum_5():
    observations = demand_sample([800, 1200, 1800, 2200]) + [
        demand_observation("B0X", None),
        demand_observation("B0Y", -10),
        demand_observation("B0Z", 99999, period="quarter"),
        demand_observation("B0W", 99999, source="erp"),
        demand_observation("B0V", 99999, site="UK"),
    ]
    result = score_demand(observations, keyword=KEYWORD, site=SITE)
    assert result.score is None
    assert "至少 5" in result.missing_reason
    assert dict(result.details)["sample_size"] == 4


def test_acc132_none_input_is_missing():
    result = score_demand(None, keyword=KEYWORD, site=SITE)
    assert result.score is None
    assert result.missing_reason


@pytest.mark.parametrize("bad", [18.5, True, "abc", Decimal("NaN"), object()])
def test_acc132_invalid_sales_value_rejected(bad):
    with pytest.raises(InvalidScoreInput):
        score_demand(
            [demand_observation("B01", bad)], keyword=KEYWORD, site=SITE
        )


def test_acc132_wrong_observation_type_rejected():
    with pytest.raises(InvalidScoreInput):
        score_demand(["not-an-observation"], keyword=KEYWORD, site=SITE)


def test_review_demand_reports_estimated_units():
    result = score_demand(demand_sample([800, 1200, 1800, 2200, 5000]),
                          keyword=KEYWORD, site=SITE)
    details = result.to_dict()["details"]
    assert details["estimated"] is True
    assert details["unit"] == "件"
