"""T-205 / FR-009 关键词研究输入、样本与降级边界。"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from research.config import ConfigError
from research.sourcing import (
    SourcingDataError,
    SourcingInputError,
    estimate_competition_level,
    research_keywords,
)
from sourcing_support import (
    SEED_KEYWORD,
    SITE,
    keyword_sample_payload,
    preset_payload,
    suggestion_item,
    write_json,
)


@pytest.mark.parametrize("bad_seed", ["", "   ", None, 123, True, ["pet"]])
def test_seed_keyword_invalid_rejected(bad_seed):
    with pytest.raises(SourcingInputError):
        research_keywords(bad_seed, SITE, 20)


@pytest.mark.parametrize("bad_max", [-1, -100, True, False, "20", 2.0, None])
def test_max_keywords_invalid_rejected(bad_max):
    with pytest.raises(SourcingInputError):
        research_keywords(SEED_KEYWORD, SITE, bad_max)


def test_unsupported_site_rejected_before_reading_sample():
    with pytest.raises(ConfigError):
        research_keywords(SEED_KEYWORD, "UK", 20)


def test_max_keywords_zero_returns_empty_with_low_confidence():
    result = research_keywords(SEED_KEYWORD, SITE, 0)

    assert result.keywords == ()
    assert result.groups.core == ()
    assert result.groups.long_tail == ()
    assert result.groups.low_competition == ()
    assert result.empty is True
    assert result.available is False
    assert result.confidence == "Low"
    assert result.truncated is True
    explanation = " ".join(result.notes) + (result.message or "")
    assert "最大关键词数" in explanation
    assert result.to_dict()["keywords"] == []
    assert result.to_dict()["groups"] == {
        "core": [],
        "long_tail": [],
        "low_competition": [],
    }


def test_unknown_seed_without_preset_returns_empty_low_not_fabricated(tmp_path):
    sample = write_json(
        tmp_path,
        "suggestions.json",
        keyword_sample_payload([suggestion_item("pet water fountain filter")]),
    )
    preset = write_json(
        tmp_path, "preset.json", preset_payload(["only known seed phrase"], seed="known")
    )

    result = research_keywords(
        "unknown seed phrase",
        SITE,
        20,
        suggestions_path=sample,
        preset_path=preset,
    )

    assert result.keywords == ()
    assert result.empty is True
    assert result.available is False
    assert result.fallback_used is True
    assert result.data_source == "预设扩展词"
    assert result.confidence == "Low"
    assert result.message
    assert "预设扩展词" in result.message or "预设扩展词" in " ".join(result.notes)


def test_missing_suggestion_and_missing_preset_returns_empty_low(tmp_path):
    result = research_keywords(
        SEED_KEYWORD,
        SITE,
        20,
        suggestions_path=tmp_path / "missing_suggestions.json",
        preset_path=tmp_path / "missing_preset.json",
    )

    assert result.keywords == ()
    assert result.empty is True
    assert result.available is False
    assert result.confidence == "Low"
    assert result.message
    assert result.to_dict()["keywords"] == []
    assert "Traceback" not in str(result.to_dict())


def test_malformed_suggestion_json_treated_as_unavailable_and_falls_back(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{not-json", encoding="utf-8")

    result = research_keywords(
        SEED_KEYWORD, SITE, 20, suggestions_path=broken
    )

    assert result.fallback_used is True
    assert result.data_source == "预设扩展词"
    assert result.keywords
    assert all(item.data_label == "预设扩展词" for item in result.keywords)
    assert all(item.search_volume is None for item in result.keywords)


def test_suggestion_json_with_non_object_root_treated_as_unavailable(tmp_path):
    path = write_json(tmp_path, "array.json", [suggestion_item()])

    result = research_keywords(
        SEED_KEYWORD, SITE, 20, suggestions_path=path
    )

    assert result.fallback_used is True
    assert result.data_source == "预设扩展词"
    assert all(item.search_volume is None for item in result.keywords)


@pytest.mark.parametrize(
    "payload",
    [
        {"version": "v1", "seeds": []},
        {"version": "v1", "seeds": {SEED_KEYWORD: "not-a-list"}},
        {"version": "v1", "seeds": {SEED_KEYWORD: ["not-an-object"]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": ""}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": "pet fountain", "search_volume": -1}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": "pet fountain", "search_volume": 1.5}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": "pet fountain", "search_volume": True}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": "pet fountain", "search_volume": "abc"}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": "pet fountain", "suggested_cpc": "-1"}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": "pet fountain", "suggested_cpc": 0.5}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": "pet fountain", "suggested_cpc": True}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": "pet fountain", "suggested_cpc": "1" + "0" * 60}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: [{"keyword": "pet fountain", "suggested_cpc": "1e1001"}]}},
        {"version": "v1", "seeds": {SEED_KEYWORD: []}, "available": "yes"},
    ],
)
def test_malformed_suggestion_sample_rejected_as_data_error(tmp_path, payload):
    path = write_json(tmp_path, "bad.json", payload)

    with pytest.raises(SourcingDataError):
        research_keywords(SEED_KEYWORD, SITE, 20, suggestions_path=path)


def test_preset_sample_invalid_schema_rejected(tmp_path):
    missing = tmp_path / "missing.json"
    bad_preset = write_json(
        tmp_path,
        "bad_preset.json",
        {"version": "v1", "label": "预设扩展词", "seeds": {SEED_KEYWORD: "not-a-list"}},
    )

    with pytest.raises(SourcingDataError):
        research_keywords(
            SEED_KEYWORD,
            SITE,
            20,
            suggestions_path=missing,
            preset_path=bad_preset,
        )


def test_missing_volume_and_cpc_stay_none_not_zero(tmp_path):
    items = [
        {"keyword": "pet water fountain filter", "search_volume": None, "suggested_cpc": None},
        {"keyword": "pet water fountain pump"},
    ]
    path = write_json(tmp_path, "sparse.json", keyword_sample_payload(items))

    result = research_keywords(SEED_KEYWORD, SITE, 20, suggestions_path=path)

    assert len(result.keywords) == 2
    for item in result.keywords:
        assert item.search_volume is None
        assert item.suggested_cpc is None
        data = item.to_dict()
        assert data["search_volume"] is None
        assert data["suggested_cpc"] is None


def test_suggestion_keyword_trimmed_and_preset_cpc_none(tmp_path):
    path = write_json(
        tmp_path,
        "padded.json",
        keyword_sample_payload([suggestion_item("  pet water fountain pump  ")]),
    )

    result = research_keywords(SEED_KEYWORD, SITE, 20, suggestions_path=path)

    assert result.keywords[0].keyword == "pet water fountain pump"
    assert result.keywords[0].word_count == 4
    assert result.keywords[0].is_long_tail is True
    assert result.keywords[0].is_preset is False
    assert result.keywords[0].data_label is None


def test_cpc_entry_precision_and_decimal_preserved(tmp_path):
    items = [
        suggestion_item("pet water fountain filter", search_volume=1200, suggested_cpc="0.123456"),
        suggestion_item("pet water fountain pump", search_volume=1200, suggested_cpc=1),
    ]
    path = write_json(tmp_path, "precision.json", keyword_sample_payload(items))

    result = research_keywords(SEED_KEYWORD, SITE, 20, suggestions_path=path)

    assert result.keywords[0].search_volume == 1200
    # 对象字段保留全精度 Decimal；to_dict 展示两位 ROUND_HALF_UP（Q-031）。
    assert result.keywords[0].suggested_cpc == Decimal("0.123456")
    assert result.keywords[1].suggested_cpc == Decimal("1")
    assert result.keywords[0].to_dict()["suggested_cpc"] == "0.12"
    assert result.keywords[1].to_dict()["suggested_cpc"] == "1.00"


@pytest.mark.parametrize(
    "raw, expected_display",
    [
        ("1", "1.00"),
        ("0.123456", "0.12"),
        ("10.005", "10.01"),
        ("1.2300", "1.23"),
        ("0.005", "0.01"),
        ("0", "0.00"),
    ],
)
def test_cpc_display_uses_two_decimal_round_half_up(tmp_path, raw, expected_display):
    """D-1：建议 CPC 展示两位 ROUND_HALF_UP，与金额口径一致（Q-031）。"""
    path = write_json(
        tmp_path,
        "cpc_display.json",
        keyword_sample_payload([suggestion_item(suggested_cpc=raw)]),
    )

    result = research_keywords(SEED_KEYWORD, SITE, 20, suggestions_path=path)

    item = result.keywords[0]
    assert item.suggested_cpc == Decimal(raw)
    assert item.to_dict()["suggested_cpc"] == expected_display
    assert result.to_dict()["keywords"][0]["suggested_cpc"] == expected_display


def test_empty_suggestion_list_returns_zero_without_preset_fallback(tmp_path):
    """D-2 固定现状：样本可用且种子词为空数组时视为合法零结果，不走预设兜底。"""
    path = write_json(tmp_path, "empty_list.json", keyword_sample_payload([]))

    result = research_keywords(SEED_KEYWORD, SITE, 20, suggestions_path=path)

    assert result.keywords == ()
    assert result.groups.core == ()
    assert result.groups.long_tail == ()
    assert result.groups.low_competition == ()
    assert result.fallback_used is False
    assert result.data_source == "Amazon 搜索建议（离线样本）"
    assert result.empty is True
    assert result.available is False
    assert result.confidence == "Low"
    assert result.total_before_truncation == 0
    assert result.truncated is False
    assert result.message
    payload = result.to_dict()
    assert payload["keywords"] == []
    assert payload["fallback_used"] is False
    assert payload["data_source"] == "Amazon 搜索建议（离线样本）"
    assert "预设扩展词" not in str(payload)


def test_chinese_keyword_grouped_as_core_and_not_low_competition(tmp_path):
    path = write_json(
        tmp_path,
        "chinese.json",
        keyword_sample_payload([suggestion_item("宠物饮水机")], seed="宠物饮水机"),
    )

    result = research_keywords("宠物饮水机", SITE, 20, suggestions_path=path)

    item = result.keywords[0]
    assert item.competition_level == "unknown"
    assert item.is_long_tail is False
    assert item.word_count is None
    assert result.groups.core == ("宠物饮水机",)
    assert result.groups.long_tail == ()
    assert result.groups.low_competition == ()


def test_long_tail_boundary_two_and_three_words():
    assert estimate_competition_level("two words") == "high"
    assert estimate_competition_level("  two   words  ") == "high"
    assert estimate_competition_level("three word phrase") == "medium"


def test_result_is_immutable():
    result = research_keywords(SEED_KEYWORD, SITE, 20)

    with pytest.raises(FrozenInstanceError):
        result.confidence = "Low"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.keywords[0].keyword = "篡改"  # type: ignore[misc]
    with pytest.raises((TypeError, AttributeError)):
        result.keywords.append(None)  # type: ignore[attr-defined]
    with pytest.raises((TypeError, AttributeError)):
        result.notes.append("x")  # type: ignore[attr-defined]

    # to_dict 返回副本，修改不影响结果。
    payload = result.to_dict()
    payload["keywords"].clear()
    payload["groups"]["core"].clear()
    assert len(result.keywords) == 20
    assert result.groups.core
