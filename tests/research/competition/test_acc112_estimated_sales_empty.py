"""T-204 / FR-007 预估销量估算标注、周期口径与空样本降级（ACC-112）。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from research.competition import (
    CompetitionDataError,
    CompetitionInputError,
    analyze_competitors,
)
from competition_support import (
    KEYWORD,
    SAMPLE_ASINS,
    SITE,
    competitor_payload,
    product_record,
    write_json,
)


def test_acc112_sample_estimated_sales_carry_estimate_label_and_month_period():
    result = analyze_competitors(keyword=KEYWORD, site=SITE)

    expected = {
        "B0PET00001": (1200, "bsr"),
        "B0PET00002": (600, "bsr"),
        "B0PET00003": (3000, "bsr"),
        "B0PET00004": (200, "bsr"),
        "B0PET00005": (1550, "review_count"),
    }
    for competitor in result.competitors:
        sales = competitor.estimated_sales
        value, method = expected[competitor.asin]
        assert sales.value == value
        assert sales.method == method
        assert sales.label == "估算"
        assert sales.period == "month"
        assert sales.unit == "件/月"
        assert sales.is_monthly is True
        assert sales.monthly_sales == value
        assert competitor.monthly_sales == value
        assert "估算" in str(sales)
        assert "件/月" in str(sales)

        as_dict = sales.to_dict()
        assert as_dict["value"] == value
        assert as_dict["label"] == "估算"
        assert as_dict["period"] == "month"
        assert as_dict["period_label"] == "月"
        assert as_dict["unit"] == "件/月"
        assert as_dict["is_monthly"] is True
        assert as_dict["method"] == method


def test_acc112_bsr_bands_and_review_count_fallback(tmp_path):
    products = []
    expected = {}

    def add(asin: str, **overrides) -> None:
        products.append(product_record(asin=asin, **overrides))

    # BSR 分段边界：上限含端点。
    for index, (bsr, value) in enumerate(
        [
            (100, 3000),
            (101, 1200),
            (500, 1200),
            (501, 600),
            (1000, 600),
            (1001, 200),
            (5000, 200),
            (5001, 80),
            (10000, 80),
            (10001, 20),
            (50000, 20),
            (50001, 5),
        ]
    ):
        asin = f"B0BSR{index:04d}"
        add(asin, bsr=bsr, review_count=5000)
        expected[asin] = (value, "bsr")

    # 无 BSR 时按评论数估算：310 * 5 = 1550。
    add("B0REV00001", bsr=None, review_count=310)
    expected["B0REV00001"] = (1550, "review_count")

    # BSR 为 0 视为缺失，回退评论数。
    add("B0REV00002", bsr=0, review_count=12)
    expected["B0REV00002"] = (60, "review_count")

    # 评论数为 0 且无 BSR：无估算依据，不补 0。
    add("B0NONE0001", bsr=None, review_count=0)
    expected["B0NONE0001"] = (None, None)

    # 两者都缺失：不编造销量。
    add("B0NONE0002", bsr=None, review_count=None)
    expected["B0NONE0002"] = (None, None)

    asins = [item["asin"] for item in products]
    path = write_json(
        tmp_path,
        "sales_bands.json",
        competitor_payload(products, keywords={"销量测试": asins}),
    )
    result = analyze_competitors(keyword="销量测试", data_path=path)

    for competitor in result.competitors:
        value, method = expected[competitor.asin]
        sales = competitor.estimated_sales
        assert sales.value == value, competitor.asin
        assert sales.method == method, competitor.asin
        if value is None:
            assert sales.monthly_sales is None
            assert sales.is_monthly is False
            assert sales.note
            assert sales.label == "估算"


@pytest.mark.parametrize(
    "period",
    [
        "month",
        "monthly",
        "per_month",
        "月",
        "件/月",
        "MONTHLY",
        " Per_Month ",
        " 月 ",
        " 件/月 ",
    ],
)
def test_acc112_q137_monthly_period_whitelist_all_treated_as_monthly(
    tmp_path, period
):
    product = product_record(asin="B0MON00001", period=period, bsr=120, review_count=1000)
    path = write_json(
        tmp_path,
        "monthly_period.json",
        competitor_payload(
            [product],
            keywords={"月周期白名单": ["B0MON00001"]},
        ),
    )

    result = analyze_competitors(keyword="月周期白名单", data_path=path)

    sales = result.competitors[0].estimated_sales
    assert sales.value == 1200
    assert sales.monthly_sales == 1200
    assert sales.is_monthly is True
    assert sales.period == "month"
    assert sales.label == "估算"
    assert result.competitors[0].monthly_sales == 1200
    payload = sales.to_dict()
    assert payload["value"] == 1200
    assert payload["is_monthly"] is True
    assert payload["period"] == "month"
    assert payload["period_label"] == "月"


@pytest.mark.parametrize(
    "period",
    ["week", "quarter", "", "   ", "yearly", "unknown_period"],
)
def test_acc112_q137_non_whitelist_periods_not_treated_as_monthly(tmp_path, period):
    product = product_record(asin="B0NON00001", period=period, bsr=120, review_count=1000)
    path = write_json(
        tmp_path,
        "non_monthly_period.json",
        competitor_payload(
            [product],
            keywords={"非月周期": ["B0NON00001"]},
        ),
    )

    result = analyze_competitors(keyword="非月周期", data_path=path)

    sales = result.competitors[0].estimated_sales
    assert sales.value is None
    assert sales.monthly_sales is None
    assert sales.is_monthly is False
    assert result.competitors[0].monthly_sales is None
    if period.strip():
        assert sales.period == period.strip().casefold()
    else:
        assert sales.period is None
    assert sales.note
    payload = sales.to_dict()
    assert payload["value"] is None
    assert payload["is_monthly"] is False


@pytest.mark.parametrize("period", [None, "week", "year", ""])
def test_q170_non_monthly_sales_have_no_monthly_unit(tmp_path, period):
    product = product_record(asin="B0NON00001", period=period, bsr=120)
    path = write_json(tmp_path, "unit.json", competitor_payload(
        [product], keywords={"非月周期": ["B0NON00001"]},
    ))
    result = analyze_competitors(keyword="非月周期", data_path=path)
    sales = result.competitors[0].estimated_sales
    assert sales.unit is None
    assert sales.to_dict()["unit"] is None
    assert sales.monthly_sales is None


def test_acc112_unknown_period_is_not_treated_as_monthly_sales(tmp_path):
    products = [
        product_record(asin="B0UNK00001", period=None),
        product_record(asin="B0UNK00002", period="week"),
    ]
    products[0].pop("period")
    path = write_json(
        tmp_path,
        "unknown_period.json",
        competitor_payload(
            products,
            keywords={"周期测试": ["B0UNK00001", "B0UNK00002"]},
        ),
    )

    result = analyze_competitors(keyword="周期测试", data_path=path)

    missing_period = result.competitors[0].estimated_sales
    assert missing_period.value is None
    assert missing_period.period is None
    assert missing_period.is_monthly is False
    assert missing_period.monthly_sales is None
    assert missing_period.note
    assert result.competitors[0].monthly_sales is None

    weekly = result.competitors[1].estimated_sales
    assert weekly.value is None
    assert weekly.period == "week"
    assert weekly.is_monthly is False
    assert weekly.monthly_sales is None
    assert weekly.note
    assert weekly.to_dict()["is_monthly"] is False
    assert result.competitors[1].monthly_sales is None


def test_acc112_empty_sample_returns_zero_count_empty_list_and_low_confidence():
    results = [
        analyze_competitors(keyword="不存在的关键词", site=SITE),
        analyze_competitors(keyword=None, asins=None, site=SITE),
        analyze_competitors(keyword="", asins=[], site=SITE),
        analyze_competitors(asins="", site=SITE),
        analyze_competitors(asins=["B0NOTEXIST0"], site=SITE),
    ]
    for result in results:
        assert result.competitors == ()
        assert result.competitor_count == 0
        assert result.asins == ()
        assert result.confidence == "Low"
        assert result.price_range.min is None
        assert result.price_range.max is None
        assert result.avg_rating is None
        assert result.notes
        payload = result.to_dict()
        assert payload["competitors"] == []
        assert payload["competitor_count"] == 0
        assert payload["confidence"] == "Low"
        assert payload["price_range"] == {
            "min": None,
            "max": None,
            "currency": "USD",
        }
        assert payload["avg_rating"] is None


def test_acc112_missing_or_invalid_data_file_returns_empty_with_low_confidence(
    tmp_path,
):
    missing = tmp_path / "no_such_competitors.json"
    result = analyze_competitors(keyword=KEYWORD, data_path=missing)
    assert result.competitor_count == 0
    assert result.competitors == ()
    assert result.confidence == "Low"
    assert result.notes

    broken = tmp_path / "broken_competitors.json"
    broken.write_text("{broken", encoding="utf-8")
    degraded = analyze_competitors(keyword=KEYWORD, data_path=broken)
    assert degraded.competitor_count == 0
    assert degraded.competitors == ()
    assert degraded.confidence == "Low"
    assert degraded.notes


def test_acc112_invalid_input_types_rejected():
    with pytest.raises(CompetitionInputError):
        analyze_competitors(keyword=123)
    with pytest.raises(CompetitionInputError):
        analyze_competitors(asins=[123])
    with pytest.raises(CompetitionInputError):
        analyze_competitors(asins=123)


@pytest.mark.parametrize(
    "record",
    [
        product_record(asin="B0BADR0001", rating="9.9"),
        product_record(asin="B0BADR0002", rating="-1"),
        product_record(asin="B0BADP0001", price="-1"),
        product_record(asin="B0BADP0002", price="abc"),
        product_record(asin="B0BADB0001", bsr=-5),
        product_record(asin="B0BADB0002", review_count=-1),
    ],
)
def test_acc112_invalid_product_fields_rejected(tmp_path, record):
    payload = competitor_payload([record], keywords={"坏记录": [record["asin"]]})
    path = write_json(tmp_path, "bad_products.json", payload)
    with pytest.raises(CompetitionDataError):
        analyze_competitors(keyword="坏记录", data_path=path)


def test_acc112_duplicate_product_asins_rejected(tmp_path):
    payload = competitor_payload(
        [
            product_record(asin="B0DUP00001"),
            product_record(asin="B0DUP00001"),
        ],
        keywords={"重复": ["B0DUP00001"]},
    )
    path = write_json(tmp_path, "dup_products.json", payload)
    with pytest.raises(CompetitionDataError):
        analyze_competitors(keyword="重复", data_path=path)


def test_acc112_result_is_read_only_and_deterministic():
    first = analyze_competitors(keyword=KEYWORD, site=SITE)
    second = analyze_competitors(keyword=KEYWORD, site=SITE)

    assert first.to_dict() == second.to_dict()
    assert first.competitors[0].to_dict()["price"] == "29.99"
    assert isinstance(first.competitors[0].price, Decimal)
    assert SAMPLE_ASINS[0] == "B0PET00001"
