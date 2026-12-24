"""T-205 / FR-009 关键词研究与分组（ACC-115）。"""

from __future__ import annotations

from research.sourcing import research_keywords

KEYWORD_FIELDS = (
    "keyword",
    "search_volume",
    "competition_level",
    "suggested_cpc",
    "is_long_tail",
)


def test_acc115_default_offline_sample_returns_grouped_keywords():
    result = research_keywords("pet water fountain", "US", 20)

    assert result.seed_keyword == "pet water fountain"
    assert result.site == "US"
    assert result.max_keywords == 20
    assert 0 < len(result.keywords) <= 20
    assert result.fallback_used is False
    assert result.data_source == "Amazon 搜索建议（离线样本）"
    assert result.confidence == "High"
    assert result.available is True
    assert result.empty is False

    for item in result.keywords:
        assert isinstance(item.keyword, str) and item.keyword
        assert item.search_volume is not None and item.search_volume >= 0
        assert item.competition_level in {"high", "medium", "low", "unknown"}
        assert item.suggested_cpc is not None and item.suggested_cpc > 0
        assert isinstance(item.is_long_tail, bool)
        data = item.to_dict()
        for field in KEYWORD_FIELDS:
            assert field in data, field

    # 按核心词、长尾词、低竞争词分组，三组均非空且与逐条标记一致。
    groups = result.groups
    all_keywords = {item.keyword for item in result.keywords}
    assert groups.core
    assert groups.long_tail
    assert groups.low_competition
    assert set(groups.core) | set(groups.long_tail) == all_keywords
    assert not (set(groups.core) & set(groups.long_tail))
    assert set(groups.core) == {
        item.keyword for item in result.keywords if not item.is_long_tail
    }
    assert set(groups.long_tail) == {
        item.keyword for item in result.keywords if item.is_long_tail
    }
    assert set(groups.low_competition) == {
        item.keyword
        for item in result.keywords
        if item.competition_level == "low"
    }

    payload = result.to_dict()
    assert len(payload["keywords"]) == len(result.keywords)
    for group_name in ("core", "long_tail", "low_competition"):
        assert group_name in payload["groups"]
    for field in KEYWORD_FIELDS:
        assert field in payload["keywords"][0]


def test_acc115_max_keywords_truncates_to_20_and_explains():
    result = research_keywords("pet water fountain", "US", 20)

    assert len(result.keywords) == 20
    assert result.total_before_truncation > 20
    assert result.truncated is True
    explanation = " ".join(result.notes) + (result.message or "")
    assert "截断" in explanation
    assert "20" in explanation


def test_acc115_max_keywords_changed_to_5_returns_five():
    full = research_keywords("pet water fountain", "US", 20)
    five = research_keywords("pet water fountain", "US", 5)

    assert len(five.keywords) == 5
    assert five.keywords == full.keywords[:5]
    assert five.max_keywords == 5
    assert five.truncated is True
    assert five.total_before_truncation == full.total_before_truncation
    assert len(five.to_dict()["keywords"]) == 5
