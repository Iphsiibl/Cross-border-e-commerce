"""T-205 / FR-009 建议词不可获取时使用预设扩展词兜底（ACC-117）。"""

from __future__ import annotations

from research.sourcing import PRESET_KEYWORD_LABEL, research_keywords
from sourcing_support import (
    SEED_KEYWORD,
    SITE,
    keyword_sample_payload,
    write_json,
)


def test_acc117_missing_suggestion_sample_returns_preset_keywords(tmp_path):
    missing = tmp_path / "missing_suggestions.json"

    result = research_keywords(
        SEED_KEYWORD, SITE, 20, suggestions_path=missing
    )

    assert result.fallback_used is True
    assert result.data_source == PRESET_KEYWORD_LABEL
    assert result.data_source == "预设扩展词"
    assert result.confidence == "Low"
    assert result.available is True
    assert result.keywords
    assert not missing.exists()

    for item in result.keywords:
        assert item.data_label == PRESET_KEYWORD_LABEL
        assert item.is_preset is True
        # 预设扩展词无搜索量与建议 CPC 数据：为空而非 0。
        assert item.search_volume is None
        assert item.suggested_cpc is None
        data = item.to_dict()
        assert data["data_label"] == "预设扩展词"
        assert data["search_volume"] is None
        assert data["suggested_cpc"] is None
        assert "预设扩展词" in str(data)

    payload = result.to_dict()
    assert payload["fallback_used"] is True
    assert payload["data_source"] == "预设扩展词"
    assert all(
        entry["search_volume"] is None for entry in payload["keywords"]
    )
    assert all(entry["data_label"] == "预设扩展词" for entry in payload["keywords"])


def test_acc117_unavailable_suggestion_sample_falls_back(tmp_path):
    path = write_json(
        tmp_path,
        "unavailable.json",
        keyword_sample_payload([], available=False),
    )

    result = research_keywords(SEED_KEYWORD, SITE, 20, suggestions_path=path)

    assert result.fallback_used is True
    assert result.data_source == "预设扩展词"
    assert result.confidence == "Low"
    assert result.keywords
    assert all(item.data_label == "预设扩展词" for item in result.keywords)
    assert all(item.search_volume is None for item in result.keywords)
    assert all(item.is_preset is True for item in result.keywords)
    explanation = " ".join(result.notes) + (result.message or "")
    assert "不可用" in explanation


def test_acc117_preset_keywords_still_truncated_and_explained(tmp_path):
    missing = tmp_path / "missing_suggestions.json"

    result = research_keywords(
        SEED_KEYWORD, SITE, 3, suggestions_path=missing
    )

    assert len(result.keywords) == 3
    assert result.truncated is True
    assert result.total_before_truncation >= 5
    explanation = " ".join(result.notes) + (result.message or "")
    assert "截断" in explanation
    assert all(item.data_label == "预设扩展词" for item in result.keywords)
    assert all(item.search_volume is None for item in result.keywords)
