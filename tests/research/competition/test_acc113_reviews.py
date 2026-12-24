"""T-204 / FR-008 评论分析聚合、情感与关键词提取、ASIN 复用（ACC-113）。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from research.competition import (
    IMPROVEMENT_SUGGESTIONS,
    analyze_competitors,
    analyze_reviews,
)
from research.config import ConfigError
from competition_support import (
    SAMPLE_ASINS,
    SITE,
    review_record,
    reviews_payload,
    write_json,
)

REQUIRED_OUTPUT_FIELDS = {
    "asin",
    "avg_rating",
    "rating_distribution",
    "sentiment_scores",
    "top_praise_points",
    "top_pain_points",
    "improvement_suggestions",
}


def test_acc113_forty_labeled_reviews_aggregate_full_output():
    result = analyze_reviews("B0PET00001", SITE, 40)

    assert result.analyzed_review_count == 40
    assert result.avg_rating == Decimal("3.95")
    assert dict(result.rating_distribution) == {1: 2, 2: 4, 3: 6, 4: 10, 5: 18}
    assert result.sentiment_scores["positive"] == Decimal("0.6")
    assert result.sentiment_scores["neutral"] == Decimal("0.25")
    assert result.sentiment_scores["negative"] == Decimal("0.15")
    total = sum(result.sentiment_scores.values())
    assert total == Decimal("1.0000")
    assert result.confidence != "Low"

    praise = [(point.keyword, point.count) for point in result.top_praise_points]
    assert praise == [
        ("出水顺畅", 12),
        ("安静", 9),
        ("容易清洗", 7),
        ("耐用", 5),
        ("性价比高", 4),
        ("外观漂亮", 3),
        ("安装简单", 2),
    ]
    pain = [(point.keyword, point.count) for point in result.top_pain_points]
    assert pain == [
        ("漏水", 5),
        ("噪音大", 4),
        ("异味", 3),
        ("容易坏", 2),
        ("清洗困难", 2),
        ("出水小", 1),
    ]
    assert result.improvement_suggestions == (
        IMPROVEMENT_SUGGESTIONS["漏水"],
        IMPROVEMENT_SUGGESTIONS["噪音大"],
        IMPROVEMENT_SUGGESTIONS["异味"],
        IMPROVEMENT_SUGGESTIONS["容易坏"],
        IMPROVEMENT_SUGGESTIONS["清洗困难"],
        IMPROVEMENT_SUGGESTIONS["出水小"],
    )
    assert "密封" in result.improvement_suggestions[0]

    payload = result.to_dict()
    assert REQUIRED_OUTPUT_FIELDS.issubset(payload)
    assert payload["analyzed_review_count"] == 40
    assert payload["avg_rating"] == "3.95"
    assert payload["rating_distribution"] == {
        "1": 2,
        "2": 4,
        "3": 6,
        "4": 10,
        "5": 18,
    }
    assert payload["sentiment_scores"] == {
        "positive": "0.6000",
        "neutral": "0.2500",
        "negative": "0.1500",
    }
    assert payload["top_praise_points"][0] == {"keyword": "出水顺畅", "count": 12}
    assert payload["top_pain_points"][0] == {"keyword": "漏水", "count": 5}
    assert payload["improvement_suggestions"] == list(result.improvement_suggestions)


def test_acc113_max_reviews_ten_limits_analyzed_count_and_recomputes():
    full = analyze_reviews("B0PET00001", SITE, 40)
    limited = analyze_reviews("B0PET00001", SITE, 10)

    assert limited.analyzed_review_count == 10
    assert limited.avg_rating == Decimal("4.2")
    assert dict(limited.rating_distribution) == {1: 0, 2: 1, 3: 1, 4: 3, 5: 5}
    assert limited.sentiment_scores["positive"] == Decimal("0.6")
    assert limited.sentiment_scores["neutral"] == Decimal("0.3")
    assert limited.sentiment_scores["negative"] == Decimal("0.1")
    assert limited.to_dict()["avg_rating"] == "4.20"
    assert limited.to_dict()["sentiment_scores"] == {
        "positive": "0.6000",
        "neutral": "0.3000",
        "negative": "0.1000",
    }
    assert [(p.keyword, p.count) for p in limited.top_praise_points][:3] == [
        ("出水顺畅", 6),
        ("安静", 3),
        ("容易清洗", 3),
    ]
    assert [(p.keyword, p.count) for p in limited.top_pain_points] == [
        ("漏水", 1),
        ("噪音大", 1),
        ("出水小", 1),
    ]
    assert limited.improvement_suggestions
    # 截断后结果不同于全量结果，且没有污染全量输出。
    assert limited.analyzed_review_count != full.analyzed_review_count
    assert full.analyzed_review_count == 40
    assert full.avg_rating == Decimal("3.95")


def test_acc113_max_reviews_larger_than_sample_analyzes_all_available():
    result = analyze_reviews("B0PET00001", SITE, 100)

    assert result.analyzed_review_count == 40
    assert result.avg_rating == Decimal("3.95")


def test_acc113_asin_list_and_competitor_result_can_be_reused():
    competitor_result = analyze_competitors(keyword="宠物饮水机", site=SITE)
    assert competitor_result.asins == SAMPLE_ASINS

    from_single = analyze_reviews("B0PET00001", SITE, 40)
    from_list = analyze_reviews(["B0PET00001"], SITE, 40)
    from_all_asins = analyze_reviews(competitor_result.asins, SITE, 40)
    from_result_object = analyze_reviews(competitor_result, SITE, 40)

    def analysis_view(result) -> dict:
        payload = result.to_dict()
        payload.pop("asin", None)
        payload.pop("asins", None)
        return payload

    assert analysis_view(from_list) == analysis_view(from_single)
    assert analysis_view(from_all_asins) == analysis_view(from_single)
    assert analysis_view(from_result_object) == analysis_view(from_single)
    assert from_all_asins.analyzed_review_count == 40
    assert from_all_asins.asins == SAMPLE_ASINS
    assert from_result_object.asins == SAMPLE_ASINS


def test_acc113_multiple_asins_only_analyze_matching_reviews(tmp_path):
    reviews = [
        review_record(5, "positive", "出水顺畅，安静", asin="B0AAA00001", review_id="A1"),
        review_record(4, "neutral", "包装完好", asin="B0AAA00001", review_id="A2"),
        review_record(2, "negative", "漏水，噪音大", asin="B0BBB00001", review_id="B1"),
    ]
    path = write_json(tmp_path, "multi.json", reviews_payload(reviews))

    both = analyze_reviews(
        ["B0AAA00001", "B0BBB00001"],
        SITE,
        40,
        reviews_path=path,
    )
    assert both.analyzed_review_count == 3
    assert both.avg_rating == Decimal("3.67")

    only_b = analyze_reviews("B0BBB00001", SITE, 40, reviews_path=path)
    assert only_b.analyzed_review_count == 1
    assert only_b.avg_rating == Decimal("2.00")
    assert [p.keyword for p in only_b.top_pain_points] == ["漏水", "噪音大"]
    assert only_b.top_praise_points == ()

    only_unknown = analyze_reviews("B0CCC00001", SITE, 40, reviews_path=path)
    assert only_unknown.analyzed_review_count == 0
    assert only_unknown.confidence == "Low"


def test_acc113_keyword_matching_only_scans_matching_sentiment_labels(tmp_path):
    reviews = [
        review_record(5, "positive", "出水顺畅，安静", review_id="P1"),
        review_record(3, "neutral", "安静与否还没测试，先观察", review_id="N1"),
        review_record(4, "neutral", "漏水问题待观察", review_id="N2"),
        review_record(2, "negative", "不够安静，噪音大", review_id="X1"),
        review_record(1, "negative", "漏水，有异味", review_id="X2"),
    ]
    path = write_json(tmp_path, "labeled.json", reviews_payload(reviews))

    result = analyze_reviews("B0PET00001", SITE, 40, reviews_path=path)

    assert result.analyzed_review_count == 5
    assert [(p.keyword, p.count) for p in result.top_praise_points] == [
        ("出水顺畅", 1),
        ("安静", 1),
    ]
    # 中性评论中的关键词不计入称赞点；正面评论中的「漏水」不计入抱怨点。
    assert [(p.keyword, p.count) for p in result.top_pain_points] == [
        ("漏水", 1),
        ("噪音大", 1),
        ("异味", 1),
    ]
    # 负面评论中的「安静」字样不会被当作好评关键词。
    assert all(point.keyword != "安静" or point.count == 1 for point in result.top_praise_points)


def test_acc113_no_negative_keywords_yields_no_suggestions(tmp_path):
    reviews = [
        review_record(5, "positive", "出水顺畅，很满意", review_id="P1"),
        review_record(4, "positive", "安静，容易清洗", review_id="P2"),
        review_record(3, "neutral", "包装完整", review_id="N1"),
    ]
    path = write_json(tmp_path, "no_pain.json", reviews_payload(reviews))

    result = analyze_reviews("B0PET00001", SITE, 40, reviews_path=path)

    assert result.top_pain_points == ()
    assert result.improvement_suggestions == ()
    assert result.top_praise_points


def test_acc113_max_reviews_zero_treated_as_no_reviews():
    result = analyze_reviews("B0PET00001", SITE, 0)

    assert result.analyzed_review_count == 0
    assert result.avg_rating is None
    assert dict(result.rating_distribution) == {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    assert result.sentiment_scores == {
        "positive": None,
        "neutral": None,
        "negative": None,
    }
    assert result.top_praise_points == ()
    assert result.top_pain_points == ()
    assert result.improvement_suggestions == ()
    assert result.confidence == "Low"
    assert result.message
    assert "最大评论数" in result.message


@pytest.mark.parametrize("max_reviews", [-1, -10, "10", 1.5, True, False, None])
def test_acc113_invalid_max_reviews_rejected(max_reviews):
    from research.competition import CompetitionInputError

    with pytest.raises(CompetitionInputError):
        analyze_reviews("B0PET00001", SITE, max_reviews)


def test_acc113_invalid_asins_and_site_rejected():
    from research.competition import CompetitionInputError

    with pytest.raises(CompetitionInputError):
        analyze_reviews([123], SITE, 10)
    with pytest.raises(CompetitionInputError):
        analyze_reviews(123, SITE, 10)
    with pytest.raises(ConfigError):
        analyze_reviews("B0PET00001", "UK", 10)
