"""T-205 / FR-009、FR-011 并发只读、共享样本不变与重复调用稳定。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import research.sourcing as sourcing
from research.sourcing import ExchangeRate, PriceRange, research_keywords, source_suppliers

PRODUCT = "宠物饮水机"
SEED_KEYWORD = "pet water fountain"
SITE = "US"


def _data_dir() -> Path:
    return Path(sourcing.__file__).resolve().parent / "data"


def _data_hashes() -> dict[str, str]:
    data_dir = _data_dir()
    return {
        path.name: sha256(path.read_bytes()).hexdigest()
        for path in sorted(data_dir.glob("*.json"))
    }


def test_concurrent_calls_return_identical_results_and_do_not_modify_samples(tmp_path):
    missing = tmp_path / "missing_suggestions.json"
    rate = ExchangeRate(
        base="CNY",
        quote="USD",
        rate="0.14",
        source="测试汇率来源",
        as_of="2026-12-24",
    )

    expected = {
        "keywords20": research_keywords(SEED_KEYWORD, SITE, 20).to_dict(),
        "keywords5": research_keywords(SEED_KEYWORD, SITE, 5).to_dict(),
        "fallback": research_keywords(
            SEED_KEYWORD, SITE, 20, suggestions_path=missing
        ).to_dict(),
        "suppliers1688": source_suppliers(
            PRODUCT,
            price_range=PriceRange("20.00", "50.00", "CNY"),
            moq=100,
            platform="1688",
        ).to_dict(),
        "grouped": source_suppliers(PRODUCT).to_dict(),
        "unified": source_suppliers(
            PRODUCT, exchange_rate=rate
        ).to_dict(),
        "missing_product": source_suppliers("不存在的产品").to_dict(),
    }

    hashes_before = _data_hashes()
    assert hashes_before

    def task(kind: str) -> dict:
        if kind == "keywords20":
            return research_keywords(SEED_KEYWORD, SITE, 20).to_dict()
        if kind == "keywords5":
            return research_keywords(SEED_KEYWORD, SITE, 5).to_dict()
        if kind == "fallback":
            return research_keywords(
                SEED_KEYWORD, SITE, 20, suggestions_path=missing
            ).to_dict()
        if kind == "suppliers1688":
            return source_suppliers(
                PRODUCT,
                price_range=PriceRange("20.00", "50.00", "CNY"),
                moq=100,
                platform="1688",
            ).to_dict()
        if kind == "grouped":
            return source_suppliers(PRODUCT).to_dict()
        if kind == "unified":
            return source_suppliers(PRODUCT, exchange_rate=rate).to_dict()
        if kind == "missing_product":
            return source_suppliers("不存在的产品").to_dict()
        raise AssertionError(kind)

    kinds = list(expected) * 4
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(task, kinds))

    for kind, result in zip(kinds, results):
        assert result == expected[kind], kind

    assert _data_hashes() == hashes_before


def test_repeated_sequential_calls_are_stable():
    rate = ExchangeRate(
        base="CNY",
        quote="USD",
        rate="0.14",
        source="测试汇率来源",
        as_of="2026-12-24",
    )
    assert (
        research_keywords(SEED_KEYWORD, SITE, 20).to_dict()
        == research_keywords(SEED_KEYWORD, SITE, 20).to_dict()
    )
    assert (
        source_suppliers(PRODUCT).to_dict()
        == source_suppliers(PRODUCT).to_dict()
    )
    assert (
        source_suppliers(PRODUCT, exchange_rate=rate).to_dict()
        == source_suppliers(PRODUCT, exchange_rate=rate).to_dict()
    )
