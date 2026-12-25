"""T-205 / FR-011 跨币种报价分组与可追溯汇率折算排序（ACC-121）。"""

from __future__ import annotations

from decimal import Decimal

from research.sourcing import ExchangeRate, source_suppliers
from sourcing_support import PRODUCT, mixed_quotes, supplier_payload, write_json

FX_SOURCE = "国家外汇管理局 2026-12-24 中间价"


def _mixed_sample(tmp_path):
    return write_json(
        tmp_path,
        "mixed_suppliers.json",
        supplier_payload({PRODUCT: mixed_quotes()}),
    )


def test_acc121_without_traceable_rate_groups_by_currency(tmp_path):
    path = _mixed_sample(tmp_path)

    result = source_suppliers(PRODUCT, suppliers_path=path)

    assert result.comparison_mode == "grouped_by_currency"
    assert result.unified_currency is None
    assert result.price_range is None
    assert result.cross_currency_ranking is False
    assert result.exchange_rate is None
    assert result.confidence == "Medium"
    assert result.empty is False
    assert len(result.groups) == 2
    assert len(result.suppliers) == 6

    groups = {group.currency: group for group in result.groups}
    assert set(groups) == {"CNY", "USD"}

    cny = groups["CNY"]
    usd = groups["USD"]
    assert [item.price for item in cny.suppliers] == [
        Decimal("28.50"),
        Decimal("31.00"),
        Decimal("35.00"),
        Decimal("42.00"),
    ]
    assert [item.price for item in usd.suppliers] == [
        Decimal("4.20"),
        Decimal("5.10"),
    ]
    assert all(item.currency == "CNY" for item in cny.suppliers)
    assert all(item.currency == "USD" for item in usd.suppliers)
    assert cny.price_range.currency == "CNY"
    assert cny.price_range.min == Decimal("28.50")
    assert cny.price_range.max == Decimal("42.00")
    assert usd.price_range.currency == "USD"
    assert usd.price_range.min == Decimal("4.20")
    assert usd.price_range.max == Decimal("5.10")

    # 保留原报价，不把任何一侧折算成另一币种。
    for item in result.suppliers:
        assert item.converted_price is None
        assert item.converted_currency is None
    by_id = {item.supplier_id: item for item in result.suppliers}
    assert by_id["1688-S002"].price == Decimal("28.50")
    assert by_id["1688-S002"].currency == "CNY"
    assert by_id["ALI-S001"].price == Decimal("4.20")
    assert by_id["ALI-S001"].currency == "USD"

    explanation = " ".join(result.notes) + (result.message or "")
    assert "按币种分组" in explanation

    payload = result.to_dict()
    assert payload["price_range"] is None
    assert payload["unified_currency"] is None
    assert payload["cross_currency_ranking"] is False
    assert len(payload["groups"]) == 2
    payload_groups = {group["currency"]: group for group in payload["groups"]}
    assert payload_groups["CNY"]["price_range"]["min"] == "28.50"
    assert payload_groups["USD"]["price_range"]["min"] == "4.20"


def test_acc121_traceable_rate_unifies_ranking_and_labels_source(tmp_path):
    path = _mixed_sample(tmp_path)
    rate = ExchangeRate(
        base="CNY",
        quote="USD",
        rate="0.14",
        source=FX_SOURCE,
        as_of="2026-12-24",
    )

    result = source_suppliers(PRODUCT, suppliers_path=path, exchange_rate=rate)

    assert result.comparison_mode == "unified_currency"
    assert result.unified_currency == "USD"
    assert result.cross_currency_ranking is True
    assert result.confidence == "High"
    assert len(result.suppliers) == 6

    # 折算后统一按 USD 升序：3.99、4.20、4.34、4.90、5.10、5.88。
    assert [item.supplier_id for item in result.suppliers] == [
        "1688-S002",
        "ALI-S001",
        "1688-S004",
        "1688-S001",
        "ALI-S002",
        "1688-S003",
    ]
    assert [item.converted_price for item in result.suppliers] == [
        Decimal("3.99"),
        Decimal("4.20"),
        Decimal("4.34"),
        Decimal("4.90"),
        Decimal("5.10"),
        Decimal("5.88"),
    ]
    assert all(item.converted_currency == "USD" for item in result.suppliers)

    # 保留原报价与原币种。
    by_id = {item.supplier_id: item for item in result.suppliers}
    assert by_id["1688-S002"].price == Decimal("28.50")
    assert by_id["1688-S002"].currency == "CNY"
    assert by_id["ALI-S001"].price == Decimal("4.20")
    assert by_id["ALI-S001"].currency == "USD"

    assert result.price_range is not None
    assert result.price_range.currency == "USD"
    assert result.price_range.min == Decimal("3.99")
    assert result.price_range.max == Decimal("5.88")

    fx = result.exchange_rate
    assert fx is not None
    assert fx.base == "CNY"
    assert fx.quote == "USD"
    assert fx.rate == Decimal("0.14")
    assert fx.source == FX_SOURCE
    assert fx.as_of == "2026-12-24"
    assert fx.direction == "1 CNY = 0.14 USD"

    explanation = " ".join(result.notes) + (result.message or "")
    assert FX_SOURCE in explanation

    payload = result.to_dict()
    assert payload["exchange_rate"]["source"] == FX_SOURCE
    assert payload["exchange_rate"]["as_of"] == "2026-12-24"
    assert payload["exchange_rate"]["rate"] == "0.14"
    assert payload["exchange_rate"]["direction"] == "1 CNY = 0.14 USD"
    assert payload["suppliers"][0]["converted_price"] == "3.99"
    assert payload["suppliers"][0]["converted_currency"] == "USD"
    assert payload["suppliers"][0]["price"] == "28.50"
    assert payload["suppliers"][0]["currency"] == "CNY"
    assert payload["price_range"]["min"] == "3.99"
    assert payload["price_range"]["max"] == "5.88"


def test_acc121_reverse_rate_direction_unifies_to_quote_currency(tmp_path):
    path = _mixed_sample(tmp_path)
    rate = ExchangeRate(
        base="USD",
        quote="CNY",
        rate="7",
        source="测试汇率来源",
        as_of="2026-12-24",
    )

    result = source_suppliers(PRODUCT, suppliers_path=path, exchange_rate=rate)

    assert result.comparison_mode == "unified_currency"
    assert result.unified_currency == "CNY"
    assert [item.supplier_id for item in result.suppliers] == [
        "1688-S002",
        "ALI-S001",
        "1688-S004",
        "1688-S001",
        "ALI-S002",
        "1688-S003",
    ]
    assert [item.converted_price for item in result.suppliers] == [
        Decimal("28.50"),
        Decimal("29.40"),
        Decimal("31.00"),
        Decimal("35.00"),
        Decimal("35.70"),
        Decimal("42.00"),
    ]
    assert result.exchange_rate is not None
    assert result.exchange_rate.direction == "1 USD = 7 CNY"
    assert result.price_range.currency == "CNY"
    assert result.price_range.min == Decimal("28.50")
    assert result.price_range.max == Decimal("42.00")
