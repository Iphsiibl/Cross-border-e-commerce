"""T-204 / FR-006～008 并发只读、共享样本不变与不可变结果验证。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from hashlib import sha256
from pathlib import Path

import pytest

import research.competition as competition
from research.competition import (
    analyze_competitors,
    analyze_reviews,
    build_category_tree,
)

KEYWORD = "宠物饮水机"
SITE = "US"


def _data_dir() -> Path:
    return Path(competition.__file__).resolve().parent / "data"


def _data_hashes() -> dict[str, str]:
    data_dir = _data_dir()
    return {
        path.name: sha256(path.read_bytes()).hexdigest()
        for path in sorted(data_dir.glob("*.json"))
    }


def test_concurrent_calls_return_identical_results_and_do_not_modify_samples():
    expected_category = build_category_tree().to_dict()
    expected_drill = build_category_tree("宠物用品", 1).to_dict()
    expected_missing = build_category_tree("不存在节点").to_dict()
    expected_competitors = analyze_competitors(keyword=KEYWORD, site=SITE).to_dict()
    expected_competitors_subset = analyze_competitors(
        asins=["B0PET00005", "B0PET00001"], site=SITE
    ).to_dict()
    expected_reviews_40 = analyze_reviews("B0PET00001", SITE, 40).to_dict()
    expected_reviews_10 = analyze_reviews("B0PET00001", SITE, 10).to_dict()
    expected_empty = analyze_reviews("B0PET00001", SITE, 0).to_dict()

    hashes_before = _data_hashes()
    assert hashes_before

    def task(kind: str) -> dict:
        if kind == "category":
            return build_category_tree().to_dict()
        if kind == "drill":
            return build_category_tree("宠物用品", 1).to_dict()
        if kind == "missing":
            return build_category_tree("不存在节点").to_dict()
        if kind == "competitors":
            return analyze_competitors(keyword=KEYWORD, site=SITE).to_dict()
        if kind == "subset":
            return analyze_competitors(
                asins=["B0PET00005", "B0PET00001"], site=SITE
            ).to_dict()
        if kind == "reviews40":
            return analyze_reviews("B0PET00001", SITE, 40).to_dict()
        if kind == "reviews10":
            return analyze_reviews("B0PET00001", SITE, 10).to_dict()
        if kind == "empty":
            return analyze_reviews("B0PET00001", SITE, 0).to_dict()
        raise AssertionError(kind)

    expected = {
        "category": expected_category,
        "drill": expected_drill,
        "missing": expected_missing,
        "competitors": expected_competitors,
        "subset": expected_competitors_subset,
        "reviews40": expected_reviews_40,
        "reviews10": expected_reviews_10,
        "empty": expected_empty,
    }
    kinds = list(expected) * 4
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(task, kinds))

    for kind, result in zip(kinds, results):
        assert result == expected[kind], kind

    assert _data_hashes() == hashes_before


def test_results_are_immutable_frozen_dataclasses_and_proxy_maps():
    category = build_category_tree()
    with pytest.raises(FrozenInstanceError):
        category.tree[0].name = "篡改"  # type: ignore[misc]
    with pytest.raises((TypeError, AttributeError)):
        category.tree[0].children.append(None)  # type: ignore[attr-defined]

    competitor = analyze_competitors(keyword=KEYWORD, site=SITE)
    with pytest.raises(FrozenInstanceError):
        competitor.competitors[0].listing_quality_score = 1  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        competitor.price_range.min = None  # type: ignore[misc]

    review = analyze_reviews("B0PET00001", SITE, 40)
    with pytest.raises(FrozenInstanceError):
        review.avg_rating = None  # type: ignore[misc]
    with pytest.raises(TypeError):
        review.rating_distribution[5] = 0  # type: ignore[index]
    with pytest.raises(TypeError):
        review.sentiment_scores["positive"] = None  # type: ignore[index]


def test_repeated_sequential_calls_stable():
    assert build_category_tree().to_dict() == build_category_tree().to_dict()
    assert (
        analyze_competitors(keyword=KEYWORD, site=SITE).to_dict()
        == analyze_competitors(keyword=KEYWORD, site=SITE).to_dict()
    )
    assert (
        analyze_reviews("B0PET00001", SITE, 10).to_dict()
        == analyze_reviews("B0PET00001", SITE, 10).to_dict()
    )
