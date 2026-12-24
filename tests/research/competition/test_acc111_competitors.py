"""T-204 / FR-007 竞品分析：价格区间、均分、竞品数量与 Listing 质量评分（ACC-111）。"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from research.competition import CompetitionDataError, analyze_competitors
from research.config import ConfigError
from competition_support import (
    KEYWORD,
    SAMPLE_ASINS,
    SITE,
    competitor_payload,
    product_record,
    write_json,
)

COMPETITOR_FIELDS = {
    "asin",
    "title",
    "price",
    "rating",
    "review_count",
    "bsr",
    "estimated_sales",
    "brand",
    "listing_quality_score",
}


def test_acc111_five_asin_sample_returns_count_range_avg_and_fields():
    result = analyze_competitors(keyword=KEYWORD, site=SITE)

    assert result.site == SITE
    assert result.competitor_count == 5
    assert len(result.competitors) == 5
    assert result.confidence != "Low"
    assert result.price_range.min == Decimal("25.00")
    assert result.price_range.max == Decimal("59.99")
    assert result.price_min == Decimal("25.00")
    assert result.price_max == Decimal("59.99")
    assert result.avg_rating == Decimal("4.34")
    assert result.asins == SAMPLE_ASINS
    assert result.missing_asins == ()

    expected_scores = {
        "B0PET00001": 100,
        "B0PET00002": 62,
        "B0PET00003": 68,
        "B0PET00004": 22,
        "B0PET00005": 42,
    }
    expected_brands = {
        "B0PET00001": "PetFlow",
        "B0PET00002": "AquaPet",
        "B0PET00003": "PetFlow",
        "B0PET00004": "HomePets",
        "B0PET00005": "AquaPet",
    }
    for competitor in result.competitors:
        assert competitor.asin in SAMPLE_ASINS
        assert competitor.title
        assert isinstance(competitor.price, Decimal)
        assert isinstance(competitor.rating, Decimal)
        assert isinstance(competitor.review_count, int)
        if competitor.asin == "B0PET00005":
            # 样本故意缺少 BSR，走评论数估算；不编造 BSR。
            assert competitor.bsr is None
        else:
            assert isinstance(competitor.bsr, int)
        assert competitor.brand == expected_brands[competitor.asin]
        assert competitor.listing_quality_score == expected_scores[competitor.asin]
        assert 0 <= competitor.listing_quality_score <= 100
        assert competitor.estimated_sales is not None
        assert competitor.monthly_sales is not None

        as_dict = competitor.to_dict()
        assert set(as_dict) == COMPETITOR_FIELDS
        assert as_dict["asin"] == competitor.asin
        assert as_dict["brand"] == competitor.brand
        assert isinstance(as_dict["listing_quality_score"], int)
        assert 0 <= as_dict["listing_quality_score"] <= 100
        assert as_dict["estimated_sales"]["value"] == competitor.monthly_sales

    payload = result.to_dict()
    assert payload["competitor_count"] == 5
    assert len(payload["competitors"]) == 5
    assert payload["price_range"] == {
        "min": "25.00",
        "max": "59.99",
        "currency": "USD",
    }
    assert payload["avg_rating"] == "4.34"
    assert payload["asins"] == list(SAMPLE_ASINS)


def test_acc111_explicit_asin_list_preserves_request_order_and_reuses_asins():
    requested = ["B0PET00005", "B0PET00003", "B0PET00001"]
    result = analyze_competitors(asins=requested, site=SITE)

    assert result.competitor_count == 3
    assert [item.asin for item in result.competitors] == requested
    assert result.asins == tuple(requested)
    assert result.price_range.min == Decimal("25.00")
    assert result.price_range.max == Decimal("42.00")
    assert result.avg_rating == Decimal("4.53")  # (4.4 + 4.7 + 4.5) / 3
    assert result.missing_asins == ()


def test_acc111_all_five_asins_input_returns_five_competitors():
    result = analyze_competitors(asins=list(SAMPLE_ASINS), site=SITE)

    assert result.competitor_count == 5
    assert [item.asin for item in result.competitors] == list(SAMPLE_ASINS)
    assert result.avg_rating == Decimal("4.34")


def test_acc111_duplicate_asins_are_deduplicated_without_inflating_count():
    result = analyze_competitors(
        asins=["B0PET00001", "B0PET00001", "B0PET00002"],
        site=SITE,
    )

    assert result.competitor_count == 2
    assert result.asins == ("B0PET00001", "B0PET00002")


def test_acc111_unknown_asin_not_fabricated_and_reported():
    result = analyze_competitors(
        asins=["B0PET00001", "B0NOPE0001"],
        site=SITE,
    )

    assert result.competitor_count == 1
    assert [item.asin for item in result.competitors] == ["B0PET00001"]
    assert result.asins == ("B0PET00001",)
    assert result.missing_asins == ("B0NOPE0001",)
    assert any("B0NOPE0001" in note for note in result.notes)


def test_acc111_unknown_keyword_returns_empty_with_low_confidence():
    result = analyze_competitors(keyword="不存在的品类", site=SITE)

    assert result.competitor_count == 0
    assert result.competitors == ()
    assert result.asins == ()
    assert result.confidence == "Low"
    assert result.price_range.min is None
    assert result.price_range.max is None
    assert result.avg_rating is None
    assert result.notes


def test_acc111_site_is_normalized_and_unsupported_site_rejected():
    normalized = analyze_competitors(keyword=KEYWORD, site=" us ")
    assert normalized.site == "US"

    with pytest.raises(ConfigError):
        analyze_competitors(keyword=KEYWORD, site="UK")
    with pytest.raises(ConfigError):
        analyze_competitors(asins=["B0PET00001"], site="DE")


def test_acc111_listing_quality_rubric_boundaries(tmp_path):
    cases: list[tuple[str, dict, int]] = []
    index = 0

    def add(overrides: dict, expected: int) -> None:
        nonlocal index
        index += 1
        asin = f"B0QUAL{index:04d}"
        cases.append((asin, overrides, expected))

    # 满分与标题长度边界（其他维度满分 80 分）。
    add({}, 100)
    for title_len, expected_title in [
        (60, 20),
        (59, 15),
        (30, 15),
        (29, 10),
        (15, 10),
        (14, 5),
        (1, 5),
        (0, 0),
    ]:
        add({"title": "t" * title_len}, 80 + expected_title)

    # 五点描述数量边界（其他维度满分 80 分）。
    for count, expected_points in [(5, 20), (4, 14), (3, 14), (2, 7), (1, 7), (0, 0)]:
        add({"bullets": ["b"] * count}, 80 + expected_points)
    add({"bullets": 4}, 94)  # 允许直接给数量

    # 图片数量边界（其他维度满分 75 分）。
    for count, expected_points in [(7, 25), (6, 18), (4, 18), (3, 10), (1, 10), (0, 0)]:
        add({"images": count}, 75 + expected_points)

    # 视频与 A+ 页面。
    add({"has_video": False}, 85)
    add({"has_a_plus": False}, 80)

    # 全部缺失时 0 分，不补分。
    add(
        {
            "title": "",
            "bullets": [],
            "images": 0,
            "has_video": False,
            "has_a_plus": False,
        },
        0,
    )

    products = [
        product_record(asin=asin, **overrides) for asin, overrides, _ in cases
    ]
    path = write_json(
        tmp_path,
        "quality.json",
        competitor_payload(
            products,
            keywords={"质量测试": [asin for asin, _, _ in cases]},
        ),
    )
    result = analyze_competitors(keyword="质量测试", data_path=path)

    assert result.competitor_count == len(cases)
    actual = {item.asin: item.listing_quality_score for item in result.competitors}
    for asin, _, expected in cases:
        assert actual[asin] == expected, asin
        assert isinstance(actual[asin], int)
        assert 0 <= actual[asin] <= 100


def test_acc111_missing_optional_listing_dimensions_default_to_zero_contribution(
    tmp_path,
):
    minimal = {
        "asin": "B0MIN00001",
        "title": "t" * 60,
        "price": "19.99",
        "brand": "MinBrand",
        "period": "month",
    }
    path = write_json(
        tmp_path,
        "minimal.json",
        competitor_payload([minimal], keywords={"最小记录": ["B0MIN00001"]}),
    )

    result = analyze_competitors(keyword="最小记录", data_path=path)

    competitor = result.competitors[0]
    assert competitor.listing_quality_score == 20
    assert competitor.review_count is None
    assert competitor.bsr is None
    assert competitor.rating is None
    assert competitor.estimated_sales.value is None
    assert result.avg_rating is None


def test_acc111_malformed_competitor_data_rejected(tmp_path):
    payload = competitor_payload(
        [product_record(asin="B0BAD00001", price="不是数字")],
        keywords={"坏数据": ["B0BAD00001"]},
    )
    path = write_json(tmp_path, "bad_price.json", payload)
    with pytest.raises(CompetitionDataError):
        analyze_competitors(keyword="坏数据", data_path=path)
