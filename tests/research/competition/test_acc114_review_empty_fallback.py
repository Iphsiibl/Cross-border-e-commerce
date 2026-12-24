"""T-204 / FR-008 空评论、评论文件缺失与模拟评论兜底标识（ACC-114）。"""

from __future__ import annotations

import json

import pytest

from research.competition import (
    CompetitionDataError,
    analyze_reviews,
)
from competition_support import (
    SITE,
    review_record,
    reviews_payload,
    write_json,
)

EMPTY_REQUIRED_FIELDS = (
    "asin",
    "avg_rating",
    "rating_distribution",
    "sentiment_scores",
    "top_praise_points",
    "top_pain_points",
    "improvement_suggestions",
    "analyzed_review_count",
    "confidence",
    "message",
)


def _assert_complete_empty_structure(result, *, expect_low: bool = True) -> None:
    assert result.analyzed_review_count == 0
    assert result.avg_rating is None
    assert dict(result.rating_distribution) == {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    assert dict(result.sentiment_scores) == {
        "positive": None,
        "neutral": None,
        "negative": None,
    }
    assert result.top_praise_points == ()
    assert result.top_pain_points == ()
    assert result.improvement_suggestions == ()
    assert result.message
    if expect_low:
        assert result.confidence == "Low"
        assert result.simulated is False
        assert result.data_label is None

    payload = result.to_dict()
    for field in EMPTY_REQUIRED_FIELDS:
        assert field in payload, field
    assert payload["analyzed_review_count"] == 0
    assert payload["avg_rating"] is None
    assert payload["rating_distribution"] == {
        "1": 0,
        "2": 0,
        "3": 0,
        "4": 0,
        "5": 0,
    }
    assert payload["sentiment_scores"] == {
        "positive": None,
        "neutral": None,
        "negative": None,
    }
    assert payload["top_praise_points"] == []
    assert payload["top_pain_points"] == []
    assert payload["improvement_suggestions"] == []
    assert payload["confidence"] == "Low"


def test_acc114_empty_review_samples_return_complete_empty_structure(tmp_path):
    empty_file = write_json(tmp_path, "empty_reviews.json", reviews_payload([]))

    result = analyze_reviews("B0PET00001", SITE, 40, reviews_path=empty_file)

    _assert_complete_empty_structure(result)
    assert "无评论" in result.message
    assert "模拟数据" not in json.dumps(result.to_dict(), ensure_ascii=False)


def test_acc114_reviews_for_other_asin_only_treated_as_no_reviews(tmp_path):
    other_file = write_json(
        tmp_path,
        "other_asin.json",
        reviews_payload(
            [review_record(5, "positive", "出水顺畅", asin="B0OTHER001", review_id="O1")]
        ),
    )

    result = analyze_reviews("B0PET00001", SITE, 40, reviews_path=other_file)

    _assert_complete_empty_structure(result)
    assert result.message


def test_acc114_missing_review_file_returns_complete_empty_structure(tmp_path):
    missing = tmp_path / "missing_reviews.json"

    result = analyze_reviews("B0PET00001", SITE, 40, reviews_path=missing)

    _assert_complete_empty_structure(result)
    assert "缺失" in result.message or "无法读取" in result.message
    assert not missing.exists()


def test_acc114_malformed_review_file_degrades_to_empty_structure(tmp_path):
    broken = tmp_path / "broken_reviews.json"
    broken.write_text("{not-json", encoding="utf-8")

    result = analyze_reviews("B0PET00001", SITE, 40, reviews_path=broken)

    _assert_complete_empty_structure(result)
    assert result.message


def test_acc114_invalid_review_schema_rejected_not_fabricated(tmp_path):
    bad = write_json(
        tmp_path,
        "bad_schema.json",
        reviews_payload(
            [
                {
                    "review_id": "B1",
                    "asin": "B0PET00001",
                    "sentiment": "positive",
                    "text": "缺少评分字段",
                }
            ]
        ),
    )

    with pytest.raises(CompetitionDataError):
        analyze_reviews("B0PET00001", SITE, 40, reviews_path=bad)


def test_acc114_simulated_reviews_fallback_is_marked_as_simulated(tmp_path):
    missing = tmp_path / "missing_reviews.json"

    result = analyze_reviews(
        "B0PET00001",
        SITE,
        40,
        reviews_path=missing,
        allow_simulated_fallback=True,
    )

    assert result.simulated is True
    assert result.data_label == "模拟数据"
    assert result.data_source == "simulated"
    assert result.analyzed_review_count == 6
    assert result.avg_rating is not None
    assert result.top_praise_points
    assert result.improvement_suggestions
    assert "模拟数据" in result.message or any("模拟数据" in note for note in result.notes)
    payload = result.to_dict()
    assert payload["simulated"] is True
    assert payload["data_label"] == "模拟数据"
    assert payload["data_source"] == "simulated"
    assert "模拟数据" in json.dumps(payload, ensure_ascii=False)


def test_acc114_simulated_fallback_respects_max_reviews(tmp_path):
    empty_file = write_json(tmp_path, "empty.json", reviews_payload([]))

    result = analyze_reviews(
        "B0PET00001",
        SITE,
        4,
        reviews_path=empty_file,
        allow_simulated_fallback=True,
    )

    assert result.simulated is True
    assert result.analyzed_review_count == 4
    assert "模拟数据" in json.dumps(result.to_dict(), ensure_ascii=False)


def test_acc114_simulated_fallback_not_used_by_default_or_when_zero_max(tmp_path):
    missing = tmp_path / "missing_reviews.json"

    default_result = analyze_reviews(
        "B0PET00001",
        SITE,
        40,
        reviews_path=missing,
    )
    _assert_complete_empty_structure(default_result)
    assert default_result.simulated is False

    zero_result = analyze_reviews(
        "B0PET00001",
        SITE,
        0,
        reviews_path=missing,
        allow_simulated_fallback=True,
    )
    _assert_complete_empty_structure(zero_result)
    assert zero_result.simulated is False
    assert zero_result.data_label is None


def test_acc114_simulated_source_missing_degrades_to_empty(tmp_path):
    missing_reviews = tmp_path / "missing_reviews.json"
    missing_simulated = tmp_path / "missing_simulated.json"

    result = analyze_reviews(
        "B0PET00001",
        SITE,
        40,
        reviews_path=missing_reviews,
        simulated_path=missing_simulated,
        allow_simulated_fallback=True,
    )

    _assert_complete_empty_structure(result)
    assert result.message


def test_acc114_real_reviews_preferred_over_simulated_even_when_fallback_enabled():
    result = analyze_reviews(
        "B0PET00001",
        SITE,
        40,
        allow_simulated_fallback=True,
    )

    assert result.simulated is False
    assert result.data_label is None
    assert result.data_source == "offline_sample"
    assert result.analyzed_review_count == 40
