"""T-205 / FR-009、FR-011 测试夹具与离线样本构造器（全部为脱敏样例）。"""

from __future__ import annotations

import json
from pathlib import Path

SITE = "US"
SEED_KEYWORD = "pet water fountain"
PRODUCT = "宠物饮水机"
SPEC = "2L"
UNIT = "件"


def write_json(directory: Path, name: str, payload: object) -> Path:
    """把离线样本写到测试临时目录，返回文件路径。"""
    path = Path(directory) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def suggestion_item(
    keyword: str = SEED_KEYWORD,
    search_volume: object = 1200,
    suggested_cpc: object = "0.60",
) -> dict:
    """构造一条离线搜索建议词样本。"""
    return {
        "keyword": keyword,
        "search_volume": search_volume,
        "suggested_cpc": suggested_cpc,
    }


def keyword_sample_payload(
    items: list[dict],
    *,
    seed: str = SEED_KEYWORD,
    site: str = SITE,
    available: bool | None = True,
    source: str = "Amazon 搜索建议（离线样本）",
) -> dict:
    """构造离线搜索建议词样本文件内容。"""
    payload: dict[str, object] = {
        "version": "keyword_suggestions_offline_v1",
        "site": site,
        "source": source,
        "seeds": {seed: list(items)},
    }
    if available is not None:
        payload["available"] = available
    return payload


def preset_payload(
    keywords: list[str] | None = None,
    *,
    seed: str = SEED_KEYWORD,
) -> dict:
    """构造预设扩展词样本文件内容。"""
    return {
        "version": "preset_keywords_offline_v1",
        "label": "预设扩展词",
        "seeds": {seed: list(keywords if keywords is not None else preset_keywords())},
    }


def preset_keywords() -> list[str]:
    """预设扩展词样例行（含 2、3、5 词，覆盖竞争度分档）。"""
    return [
        "pet water fountain filter",
        "pet water fountain pump",
        "pet water fountain stainless steel",
        "cat water fountain",
        "dog water fountain",
    ]


def supplier_record(
    supplier_id: object = "1688-S001",
    name: object = "义乌清泉宠物用品厂",
    platform: object = "1688",
    *,
    currency: object = "CNY",
    price: object = "28.50",
    min_order_qty: object = 50,
    spec: object = SPEC,
    unit: object = UNIT,
    store_rating: object = "4.8",
    total_revenue: object = "120000",
    contact_info: object = "0579-0001",
    product_url: object = "https://detail.1688.com/offer/1001.html",
    **overrides: object,
) -> dict:
    """构造一条离线供应商报价记录。"""
    record: dict[str, object] = {
        "supplier_id": supplier_id,
        "name": name,
        "platform": platform,
        "currency": currency,
        "price": price,
        "spec": spec,
        "unit": unit,
        "min_order_qty": min_order_qty,
        "store_rating": store_rating,
        "total_revenue": str(total_revenue),
        "contact_info": contact_info,
        "product_url": product_url,
    }
    record.update(overrides)
    return record


def supplier_payload(
    products: dict[str, list[dict]] | None = None,
) -> dict:
    """构造离线供应商样本文件内容。"""
    return {
        "version": "suppliers_offline_v1",
        "source": "1688 / Alibaba 离线样本",
        "products": products if products is not None else {PRODUCT: []},
    }


def four_1688_quotes() -> list[dict]:
    """四条 1688（CNY）报价，价格乱序，MOQ 均不超过 100。"""
    return [
        supplier_record(
            "1688-S001",
            "义乌清泉宠物用品厂",
            "1688",
            currency="CNY",
            price="35.00",
            min_order_qty=50,
            contact_info="0579-0001",
            product_url="https://detail.1688.com/offer/1001.html",
        ),
        supplier_record(
            "1688-S002",
            "广州沁泉宠物用品厂",
            "1688",
            currency="CNY",
            price="28.50",
            min_order_qty=100,
            contact_info="020-0002",
            product_url="https://detail.1688.com/offer/1002.html",
        ),
        supplier_record(
            "1688-S003",
            "宁波溪水宠物用品厂",
            "1688",
            currency="CNY",
            price="42.00",
            min_order_qty=20,
            contact_info="0574-0003",
            product_url="https://detail.1688.com/offer/1003.html",
        ),
        supplier_record(
            "1688-S004",
            "台州泉声宠物用品厂",
            "1688",
            currency="CNY",
            price="31.00",
            min_order_qty=50,
            contact_info="0576-0004",
            product_url="https://detail.1688.com/offer/1004.html",
        ),
    ]


def mixed_quotes() -> list[dict]:
    """同时含 1688（CNY）与 Alibaba（USD）报价，同品同规格同计价单位。"""
    return [
        supplier_record(
            "1688-S001",
            "义乌清泉宠物用品厂",
            "1688",
            currency="CNY",
            price="35.00",
            min_order_qty=50,
        ),
        supplier_record(
            "1688-S002",
            "广州沁泉宠物用品厂",
            "1688",
            currency="CNY",
            price="28.50",
            min_order_qty=100,
        ),
        supplier_record(
            "ALI-S001",
            "Shenzhen Aqua Supply Co.",
            "Alibaba",
            currency="USD",
            price="4.20",
            min_order_qty=100,
            store_rating="4.6",
            total_revenue="98000",
            contact_info="+86-755-0001",
            product_url="https://www.alibaba.com/product-detail/1001.html",
        ),
        supplier_record(
            "1688-S003",
            "宁波溪水宠物用品厂",
            "1688",
            currency="CNY",
            price="42.00",
            min_order_qty=20,
        ),
        supplier_record(
            "ALI-S002",
            "Foshan Petflow Co.",
            "Alibaba",
            currency="USD",
            price="5.10",
            min_order_qty=200,
            store_rating="4.7",
            total_revenue="150000",
            contact_info="+86-757-0002",
            product_url="https://www.alibaba.com/product-detail/1002.html",
        ),
        supplier_record(
            "1688-S004",
            "台州泉声宠物用品厂",
            "1688",
            currency="CNY",
            price="31.00",
            min_order_qty=50,
        ),
    ]
