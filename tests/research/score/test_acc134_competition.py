"""T-207 / FR-012 竞争维度原始指标计分（ACC-134）。"""

from decimal import Decimal

import pytest

from research.score import CompetitorListing, InvalidScoreInput, score_competition
from score_support import (
    acc134_competition_listings,
    competition_listings,
    competition_listings_with_top3_sum,
)


def test_acc134_cr3_60_percent_scores_60():
    result = score_competition(acc134_competition_listings())
    assert result.dimension == "competition"
    assert result.raw_value == Decimal("0.6")
    assert result.score == Decimal("60")
    assert result.missing_reason is None
    details = dict(result.details)
    assert details["named_products"] == 30
    assert details["top3_products"] == 18


@pytest.mark.parametrize(
    "top3_sum, expected_ratio, expected_score",
    [
        (4, "0.2", "100"),  # 20% 上限含端点
        (5, "0.25", "90"),  # 刚超过 20%
        (6, "0.3", "90"),
        (7, "0.35", "80"),
        (8, "0.4", "80"),
        (9, "0.45", "70"),
        (10, "0.5", "70"),
        (11, "0.55", "60"),
        (12, "0.6", "60"),
        (13, "0.65", "40"),
        (14, "0.7", "40"),
        (15, "0.75", "20"),
        (16, "0.8", "20"),
        (17, "0.85", "0"),
    ],
)
def test_acc134_seven_upper_bounds_and_just_over(
    top3_sum, expected_ratio, expected_score
):
    result = score_competition(competition_listings_with_top3_sum(top3_sum))
    assert result.raw_value == Decimal(expected_ratio)
    assert result.score == Decimal(expected_score)
    assert dict(result.details)["named_products"] == 20


def test_acc134_cleaned_named_products_19_is_missing():
    named = competition_listings(
        [(f"Brand{index}", 1) for index in range(19)]
    )
    rows = list(named)
    rows.append(CompetitorListing(asin=named[0].asin, brand=named[0].brand))
    rows.extend(
        CompetitorListing(
            asin=f"BU{index:08d}",
            brand=(None, "unknown", "未知品牌")[index % 3],
        )
        for index in range(10)
    )
    result = score_competition(rows)
    assert result.score is None
    assert result.raw_value is None
    assert "至少 20" in result.missing_reason
    assert dict(result.details)["named_products"] == 19


def test_acc134_brand_trim_and_casefold_merge_without_fuzzy_aliases():
    rows = competition_listings_with_top3_sum(12)
    result = score_competition(rows)
    assert result.raw_value == Decimal("0.6")
    assert result.score == Decimal("60")

    # 显式映射才合并别名：把 B 归并到 A 后，CR3 从 12/20 变为 13/20 -> 40 分。
    aliased_rows = competition_listings(
        [
            ("A", 4),
            ("B", 4),
            ("C", 4),
            ("B Inc", 1),
            *((f"Solo{index}", 1) for index in range(7)),
        ]
    )
    before = score_competition(aliased_rows)
    assert before.raw_value == Decimal("0.6")
    assert before.score == Decimal("60")

    after = score_competition(aliased_rows, aliases={"b": "a"})
    assert after.raw_value == Decimal("0.65")
    assert after.score == Decimal("40")


def test_acc134_only_first_30_valid_results_are_considered():
    first_30 = competition_listings(
        [("Top1", 8), ("Top2", 6), ("Top3", 4)]
        + [(f"Solo{index}", 1) for index in range(12)]
    )
    extra = competition_listings([("Extra", 20)], start_index=30)
    result = score_competition(first_30 + extra)
    assert dict(result.details)["named_products"] == 30
    assert result.raw_value == Decimal("0.6")
    assert result.score == Decimal("60")


def test_acc134_listings_without_asin_not_counted_as_valid_results():
    rows = [CompetitorListing(asin="", brand="Ghost")] * 5
    rows += competition_listings_with_top3_sum(12)
    result = score_competition(rows)
    assert dict(result.details)["named_products"] == 20
    assert result.raw_value == Decimal("0.6")


def test_acc134_none_input_is_missing():
    result = score_competition(None)
    assert result.score is None
    assert result.missing_reason


def test_acc134_invalid_listing_type_rejected():
    with pytest.raises(InvalidScoreInput):
        score_competition(["not-a-listing"])


def test_acc134_invalid_brand_type_rejected():
    with pytest.raises(InvalidScoreInput):
        score_competition([CompetitorListing(asin="B01", brand=123)])
