"""T-204 / FR-006～008 测试夹具与离线样本构造器（全部为脱敏样例）。"""

from __future__ import annotations

import json
from pathlib import Path

SITE = "US"
KEYWORD = "宠物饮水机"
SAMPLE_ASINS = (
    "B0PET00001",
    "B0PET00002",
    "B0PET00003",
    "B0PET00004",
    "B0PET00005",
)


def write_json(directory: Path, name: str, payload: object) -> Path:
    """把离线样本写到测试临时目录，返回文件路径。"""
    path = Path(directory) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def category_payload(roots: list[dict] | None = None) -> dict:
    return {
        "version": "category_tree_offline_v1",
        "source": "离线样本",
        "roots": roots if roots is not None else [],
    }


def category_node(
    node_id: str,
    name: str,
    bsr_benchmark: int = 100,
    estimated_category_size: int = 1000,
    children: list[dict] | None = None,
) -> dict:
    return {
        "node_id": node_id,
        "name": name,
        "bsr_benchmark": bsr_benchmark,
        "estimated_category_size": estimated_category_size,
        "children": children if children is not None else [],
    }


def product_record(asin: str = "B0TEST0001", **overrides: object) -> dict:
    """构造一条竞品原始记录；默认各维度为满分 Listing。"""
    record: dict[str, object] = {
        "asin": asin,
        "title": "t" * 60,
        "price": "29.99",
        "rating": "4.5",
        "review_count": 1000,
        "bsr": 120,
        "brand": "TestBrand",
        "bullets": ["a", "b", "c", "d", "e"],
        "images": 7,
        "has_video": True,
        "has_a_plus": True,
        "period": "month",
    }
    record.update(overrides)
    return record


def competitor_payload(
    products: list[dict],
    keywords: dict[str, list[str]] | None = None,
) -> dict:
    return {
        "version": "competitors_offline_v1",
        "site": SITE,
        "currency": "USD",
        "source": "离线样本",
        "keywords": keywords if keywords is not None else {KEYWORD: []},
        "products": products,
    }


def review_record(
    rating: int,
    sentiment: str,
    text: str,
    *,
    asin: str = SAMPLE_ASINS[0],
    review_id: str = "R-001",
) -> dict:
    return {
        "review_id": review_id,
        "asin": asin,
        "rating": rating,
        "sentiment": sentiment,
        "text": text,
    }


def reviews_payload(reviews: list[dict]) -> dict:
    return {
        "version": "reviews_offline_v1",
        "site": SITE,
        "source": "离线样本",
        "reviews": reviews,
    }
