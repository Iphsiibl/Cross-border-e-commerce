"""T-205 / FR-009 竞争度词长分档（ACC-116）。"""

from __future__ import annotations

import pytest

from research.sourcing import (
    SourcingInputError,
    estimate_competition_level,
    research_keywords,
)
from sourcing_support import (
    SEED_KEYWORD,
    SITE,
    keyword_sample_payload,
    suggestion_item,
    write_json,
)


def test_acc116_word_count_bands_from_offline_sample(tmp_path):
    items = [
        suggestion_item("water fountain"),
        suggestion_item("pet water fountain"),
        suggestion_item("pet water fountain pump"),
        suggestion_item("pet water fountain filter replacement"),
        suggestion_item("  stainless pet fountain  "),
        suggestion_item("宠物饮水机"),
    ]
    path = write_json(
        tmp_path, "competition_levels.json", keyword_sample_payload(items)
    )

    result = research_keywords(SEED_KEYWORD, SITE, 20, suggestions_path=path)

    by_keyword = {item.keyword: item for item in result.keywords}
    assert by_keyword["water fountain"].competition_level == "high"
    assert by_keyword["pet water fountain"].competition_level == "medium"
    assert by_keyword["pet water fountain pump"].competition_level == "medium"
    assert (
        by_keyword["pet water fountain filter replacement"].competition_level
        == "low"
    )
    assert by_keyword["stainless pet fountain"].competition_level == "medium"
    assert by_keyword["宠物饮水机"].competition_level == "unknown"

    # 3 词长尾；中文词长未知，不判长尾。
    assert by_keyword["stainless pet fountain"].is_long_tail is True
    assert by_keyword["water fountain"].is_long_tail is False
    assert by_keyword["宠物饮水机"].is_long_tail is False
    assert by_keyword["宠物饮水机"].word_count is None
    assert by_keyword["pet water fountain filter replacement"].word_count == 5


@pytest.mark.parametrize(
    "keyword, expected",
    [
        ("one", "high"),
        ("two words", "high"),
        ("three word phrase", "medium"),
        ("four word phrase here", "medium"),
        ("five word phrase here now", "low"),
        ("six word phrase here now ok", "low"),
        ("  padded three words  ", "medium"),
        ("  padded   five   words   here   now  ", "low"),
        ("宠物饮水机", "unknown"),
        ("pet 宠物 water", "unknown"),
    ],
)
def test_acc116_estimate_competition_level_bands(keyword, expected):
    assert estimate_competition_level(keyword) == expected


@pytest.mark.parametrize("bad", ["", "   ", None, 123, True, ["a", "b"]])
def test_acc116_estimate_competition_level_rejects_blank_or_non_text(bad):
    with pytest.raises(SourcingInputError):
        estimate_competition_level(bad)
