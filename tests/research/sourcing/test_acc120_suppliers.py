"""T-205 / FR-011 供应商寻源与价格区间（ACC-120）。"""

from __future__ import annotations

from decimal import Decimal

from research.sourcing import PriceRange, source_suppliers
from sourcing_support import (
    PRODUCT,
    four_1688_quotes,
    supplier_payload,
    write_json,
)

SUPPLIER_FIELDS = (
    "name",
    "platform",
    "price",
    "min_order_qty",
    "store_rating",
    "total_revenue",
    "contact_info",
    "product_url",
)


def test_acc120_four_1688_quotes_sorted_with_price_range(tmp_path):
    path = write_json(
        tmp_path,
        "suppliers_1688.json",
        supplier_payload({PRODUCT: four_1688_quotes()}),
    )

    result = source_suppliers(
        PRODUCT,
        price_range=PriceRange("20.00", "50.00", "CNY"),
        moq=100,
        platform="1688",
        suppliers_path=path,
    )

    assert result.product_name == PRODUCT
    assert result.platform == "1688"
    assert len(result.suppliers) == 4
    prices = [item.price for item in result.suppliers]
    assert prices == [Decimal("28.50"), Decimal("31.00"), Decimal("35.00"), Decimal("42.00")]
    assert prices == sorted(prices)

    for item in result.suppliers:
        assert item.platform == "1688"
        assert item.currency == "CNY"
        assert item.price > 0
        assert item.min_order_qty >= 1
        assert item.store_rating is not None
        assert item.contact_info
        assert item.product_url.startswith("https://")
        data = item.to_dict()
        for field in SUPPLIER_FIELDS:
            assert field in data, field
        assert data["price"] in {"28.50", "31.00", "35.00", "42.00"}

    assert result.price_range is not None
    assert result.price_range.min == Decimal("28.50")
    assert result.price_range.max == Decimal("42.00")
    assert result.price_range.currency == "CNY"
    assert result.comparison_mode == "single_currency"
    assert result.unified_currency == "CNY"
    assert result.cross_currency_ranking is True
    assert result.confidence == "High"
    assert result.empty is False
    assert result.available is True

    payload = result.to_dict()
    assert payload["price_range"]["min"] == "28.50"
    assert payload["price_range"]["max"] == "42.00"
    assert payload["price_range"]["currency"] == "CNY"
    assert len(payload["suppliers"]) == 4
    assert payload["suppliers"][0]["name"] == "广州沁泉宠物用品厂"
    assert payload["suppliers"][0]["price"] == "28.50"
    assert payload["suppliers"][0]["min_order_qty"] == 100
    assert payload["suppliers"][0]["store_rating"] == "4.8"


def test_acc120_default_offline_sample_supports_1688_quotes():
    result = source_suppliers(
        PRODUCT,
        price_range=PriceRange("20.00", "50.00", "CNY"),
        moq=100,
        platform="1688",
    )

    assert len(result.suppliers) == 4
    prices = [item.price for item in result.suppliers]
    assert prices == sorted(prices)
    assert result.price_range is not None
    assert result.price_range.min == prices[0]
    assert result.price_range.max == prices[-1]
    assert result.price_range.currency == "CNY"
    assert result.comparison_mode == "single_currency"
