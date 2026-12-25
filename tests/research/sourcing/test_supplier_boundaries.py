"""T-205 / FR-011 供应商寻源输入、样本、筛选与折算边界。"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from research.sourcing import (
    ExchangeRate,
    PriceRange,
    SourcingDataError,
    SourcingInputError,
    source_suppliers,
)
from sourcing_support import (
    PRODUCT,
    four_1688_quotes,
    mixed_quotes,
    supplier_payload,
    supplier_record,
    write_json,
)

FX_SOURCE = "测试汇率来源"
FX_DATE = "2026-12-24"


def _mixed_path(tmp_path):
    return write_json(
        tmp_path,
        "mixed.json",
        supplier_payload({PRODUCT: mixed_quotes()}),
    )


def _four_path(tmp_path):
    return write_json(
        tmp_path,
        "four1688.json",
        supplier_payload({PRODUCT: four_1688_quotes()}),
    )


def _rate(**overrides):
    values = dict(
        base="CNY",
        quote="USD",
        rate="0.14",
        source=FX_SOURCE,
        as_of=FX_DATE,
    )
    values.update(overrides)
    return ExchangeRate(**values)


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["", "   ", None, 123, True, ["宠物饮水机"]])
def test_invalid_product_name_rejected(bad):
    with pytest.raises(SourcingInputError):
        source_suppliers(bad)


@pytest.mark.parametrize("bad", [0, -1, True, False, 1.5, "100"])
def test_invalid_moq_rejected(bad):
    with pytest.raises(SourcingInputError):
        source_suppliers(PRODUCT, moq=bad)


def test_moq_none_means_unrestricted():
    result = source_suppliers(PRODUCT, platform="1688", moq=None)
    assert len(result.suppliers) == 4


@pytest.mark.parametrize("bad", ["", "   ", "Amazon", "ebay", 1688, True])
def test_invalid_platform_rejected(bad):
    with pytest.raises(SourcingInputError):
        source_suppliers(PRODUCT, platform=bad)


@pytest.mark.parametrize(
    "args",
    [
        ("50", "20", "CNY"),
        ("-1", "10", "CNY"),
        ("10", "-10", "CNY"),
        ("1", "10", "EUR"),
        ("1", "10", ""),
        ("abc", "10", "CNY"),
        (1.5, 10, "CNY"),
        (True, 10, "CNY"),
    ],
)
def test_price_range_invalid_rejected(args):
    with pytest.raises(SourcingInputError):
        PriceRange(*args)


def test_price_range_must_be_price_range_instance(tmp_path):
    with pytest.raises(SourcingInputError):
        source_suppliers(PRODUCT, price_range=("20", "50"))
    with pytest.raises(SourcingInputError):
        source_suppliers(PRODUCT, price_range={"min": "20", "max": "50"})


def test_exchange_rate_argument_must_be_exchange_rate_instance():
    with pytest.raises(SourcingInputError):
        source_suppliers(PRODUCT, exchange_rate={"rate": "0.14"})


@pytest.mark.parametrize(
    "rate",
    ["0", "-0.14", "abc", "", None, True, 0.14, "1" + "0" * 60, "1e1001"],
)
def test_exchange_rate_invalid_rate_rejected(rate):
    with pytest.raises(SourcingInputError):
        _rate(rate=rate)


@pytest.mark.parametrize(
    "base, quote",
    [("CNY", "CNY"), ("EUR", "USD"), (None, "USD"), ("CNY", None)],
)
def test_exchange_rate_invalid_currencies_rejected(base, quote):
    with pytest.raises(SourcingInputError):
        _rate(base=base, quote=quote)


@pytest.mark.parametrize(
    "overrides, keyword",
    [
        (dict(source=None), "来源"),
        (dict(source="   "), "来源"),
        (dict(as_of=None), "日期"),
        (dict(as_of="   "), "日期"),
        (dict(as_of="2026-13-40"), "日期"),
    ],
)
def test_exchange_rate_untraceable_is_unusable(overrides, keyword):
    rate = _rate(**overrides)
    assert rate.usable is False
    reason = rate.invalid_reason
    assert reason is not None and keyword in reason


def test_exchange_rate_usable_and_direction_text():
    rate = _rate()
    assert rate.usable is True
    assert rate.invalid_reason is None
    assert rate.value == Decimal("0.14")
    assert rate.direction == "1 CNY = 0.14 USD"


# ---------------------------------------------------------------------------
# ADR-0002 入口精度：60 位有效数字、数量级 ±1000，尾随零计入
# ---------------------------------------------------------------------------


def test_entry_precision_limits_for_price_range():
    PriceRange("1" + "0" * 59, "1" + "0" * 59, "CNY")
    with pytest.raises(SourcingInputError):
        PriceRange("1" + "0" * 60, "2", "CNY")
    # 尾随零计入有效数字（Q-048）。
    PriceRange("1." + "0" * 59, "2", "CNY")
    with pytest.raises(SourcingInputError):
        PriceRange("1." + "0" * 60, "2", "CNY")
    # 数量级含端点 ±1000。
    price = PriceRange("1e1000", "1e1000", "CNY")
    assert price.min == Decimal("1e1000")
    with pytest.raises(SourcingInputError):
        PriceRange("1e1001", "1e2001", "CNY")
    PriceRange("1e-1000", "1", "CNY")
    with pytest.raises(SourcingInputError):
        PriceRange("1e-1001", "1", "CNY")


def test_entry_precision_limits_for_exchange_rate():
    assert _rate(rate="1e1000").usable is True
    with pytest.raises(SourcingInputError):
        _rate(rate="1e1001")
    _rate(rate="1e-1000")
    with pytest.raises(SourcingInputError):
        _rate(rate="1e-1001")


@pytest.mark.parametrize(
    "price",
    [1.5, True, "1" + "0" * 60, "1e1001", "1e-1001", "abc", 0, "1." + "0" * 60],
)
def test_invalid_sample_price_rejected_as_data_error(tmp_path, price):
    record = supplier_record(price=price)
    path = write_json(
        tmp_path, "bad_price.json", supplier_payload({PRODUCT: [record]})
    )
    with pytest.raises(SourcingDataError):
        source_suppliers(PRODUCT, suppliers_path=path)


def test_integer_sample_price_interpreted_as_whole_units(tmp_path):
    record = supplier_record(price=30)
    path = write_json(
        tmp_path, "int_price.json", supplier_payload({PRODUCT: [record]})
    )
    result = source_suppliers(PRODUCT, suppliers_path=path)
    assert result.suppliers[0].price == Decimal("30")


# ---------------------------------------------------------------------------
# 空结果、无匹配与样本不可读
# ---------------------------------------------------------------------------


def _assert_empty(result):
    assert result.suppliers == ()
    assert result.groups == ()
    assert result.price_range is None
    assert result.unified_currency is None
    assert result.comparison_mode == "empty"
    assert result.cross_currency_ranking is False
    assert result.exchange_rate is None
    assert result.confidence == "Low"
    assert result.available is False
    assert result.empty is True
    assert isinstance(result.message, str) and result.message.strip()
    payload = result.to_dict()
    assert payload["suppliers"] == []
    assert payload["groups"] == []
    assert payload["price_range"] is None
    assert payload["empty"] is True
    assert "Traceback" not in str(payload)


def test_unknown_product_returns_empty_with_explanation(tmp_path):
    path = _four_path(tmp_path)
    result = source_suppliers("不存在的产品", suppliers_path=path)
    _assert_empty(result)
    assert "不存在的产品" in result.message or "不存在的产品" in " ".join(result.notes)


def test_platform_filter_no_match_returns_empty(tmp_path):
    path = _four_path(tmp_path)
    result = source_suppliers(PRODUCT, platform="Alibaba", suppliers_path=path)
    _assert_empty(result)
    explanation = result.message + " ".join(result.notes)
    assert "无匹配" in explanation or "没有符合" in explanation or "未找到" in explanation


def test_price_filter_no_match_returns_empty(tmp_path):
    path = _four_path(tmp_path)
    result = source_suppliers(
        PRODUCT,
        price_range=PriceRange("1.00", "2.00", "CNY"),
        suppliers_path=path,
    )
    _assert_empty(result)


def test_moq_filter_no_match_returns_empty(tmp_path):
    path = _four_path(tmp_path)
    result = source_suppliers(PRODUCT, moq=10, suppliers_path=path)
    _assert_empty(result)


def test_missing_supplier_sample_file_returns_empty_low(tmp_path):
    missing = tmp_path / "missing_suppliers.json"
    result = source_suppliers(PRODUCT, suppliers_path=missing)
    _assert_empty(result)
    assert "缺失" in result.message or "无法读取" in result.message
    assert "Traceback" not in result.message
    assert not missing.exists()


def test_broken_json_sample_returns_empty_low(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{not-json", encoding="utf-8")
    result = source_suppliers(PRODUCT, suppliers_path=broken)
    _assert_empty(result)


@pytest.mark.parametrize(
    "payload",
    [
        {"version": "v1", "products": []},
        {"version": "v1", "products": {PRODUCT: "not-a-list"}},
        {"version": "v1", "products": {PRODUCT: ["not-an-object"]}},
    ],
)
def test_invalid_products_container_rejected(tmp_path, payload):
    path = write_json(tmp_path, "bad_products.json", payload)
    with pytest.raises(SourcingDataError):
        source_suppliers(PRODUCT, suppliers_path=path)


# ---------------------------------------------------------------------------
# 筛选边界与排序
# ---------------------------------------------------------------------------


def test_price_and_moq_boundaries_are_inclusive(tmp_path):
    path = _four_path(tmp_path)

    all_four = source_suppliers(
        PRODUCT,
        price_range=PriceRange("28.50", "42.00", "CNY"),
        moq=100,
        suppliers_path=path,
    )
    assert [item.price for item in all_four.suppliers] == [
        Decimal("28.50"),
        Decimal("31.00"),
        Decimal("35.00"),
        Decimal("42.00"),
    ]

    inner = source_suppliers(
        PRODUCT,
        price_range=PriceRange("28.51", "41.99", "CNY"),
        moq=100,
        suppliers_path=path,
    )
    assert [item.price for item in inner.suppliers] == [
        Decimal("31.00"),
        Decimal("35.00"),
    ]

    moq_49 = source_suppliers(PRODUCT, moq=49, suppliers_path=path)
    assert [item.price for item in moq_49.suppliers] == [Decimal("42.00")]

    moq_50 = source_suppliers(PRODUCT, moq=50, suppliers_path=path)
    assert [item.price for item in moq_50.suppliers] == [
        Decimal("31.00"),
        Decimal("35.00"),
        Decimal("42.00"),
    ]


def test_platform_filter_is_case_insensitive_and_optional(tmp_path):
    path = _mixed_path(tmp_path)

    alibaba = source_suppliers(
        PRODUCT, platform="  alibaba ", suppliers_path=path
    )
    assert alibaba.platform == "Alibaba"
    assert [item.price for item in alibaba.suppliers] == [
        Decimal("4.20"),
        Decimal("5.10"),
    ]
    assert alibaba.comparison_mode == "single_currency"
    assert alibaba.unified_currency == "USD"
    assert alibaba.price_range.currency == "USD"
    assert alibaba.price_range.min == Decimal("4.20")
    assert alibaba.price_range.max == Decimal("5.10")

    cny_only = source_suppliers(PRODUCT, platform="1688", suppliers_path=path)
    assert len(cny_only.suppliers) == 4
    assert cny_only.comparison_mode == "single_currency"
    assert cny_only.unified_currency == "CNY"

    unrestricted = source_suppliers(PRODUCT, suppliers_path=path)
    assert unrestricted.comparison_mode == "grouped_by_currency"
    assert len(unrestricted.groups) == 2


def test_stable_sort_keeps_sample_order_for_equal_prices(tmp_path):
    records = [
        supplier_record("S-B", "乙厂", "1688", price="10.00"),
        supplier_record("S-A", "甲厂", "1688", price="10.00"),
        supplier_record("S-C", "丙厂", "1688", price="10.00"),
    ]
    path = write_json(
        tmp_path, "equal.json", supplier_payload({PRODUCT: records})
    )
    result = source_suppliers(PRODUCT, suppliers_path=path)
    assert [item.supplier_id for item in result.suppliers] == ["S-B", "S-A", "S-C"]
    assert result.price_range.min == Decimal("10.00")
    assert result.price_range.max == Decimal("10.00")


def test_fr011_keeps_multiple_quotes_of_same_supplier(tmp_path):
    records = [
        supplier_record("S-DUP", "同一供应商", "1688", price="11.00", spec="2L"),
        supplier_record("S-DUP", "同一供应商", "1688", price="10.00", spec="3L"),
    ]
    path = write_json(
        tmp_path, "dup.json", supplier_payload({PRODUCT: records})
    )
    result = source_suppliers(PRODUCT, suppliers_path=path)
    assert [item.supplier_id for item in result.suppliers] == ["S-DUP", "S-DUP"]
    assert [item.price for item in result.suppliers] == [
        Decimal("10.00"),
        Decimal("11.00"),
    ]


# ---------------------------------------------------------------------------
# 跨币种折算降级条件
# ---------------------------------------------------------------------------


def test_untraceable_rate_keeps_grouped_and_explains(tmp_path):
    path = _mixed_path(tmp_path)

    missing_source = source_suppliers(
        PRODUCT,
        suppliers_path=path,
        exchange_rate=_rate(source=None),
    )
    assert missing_source.comparison_mode == "grouped_by_currency"
    assert missing_source.price_range is None
    assert missing_source.exchange_rate is None
    assert "来源" in " ".join(missing_source.notes)
    assert len(missing_source.groups) == 2

    missing_date = source_suppliers(
        PRODUCT,
        suppliers_path=path,
        exchange_rate=_rate(as_of=None),
    )
    assert missing_date.comparison_mode == "grouped_by_currency"
    assert "日期" in " ".join(missing_date.notes)

    invalid_date = source_suppliers(
        PRODUCT,
        suppliers_path=path,
        exchange_rate=_rate(as_of="2026-13-40"),
    )
    assert invalid_date.comparison_mode == "grouped_by_currency"
    assert "日期" in " ".join(invalid_date.notes)
    for result in (missing_source, missing_date, invalid_date):
        assert all(item.converted_price is None for item in result.suppliers)


def test_single_currency_result_ignores_exchange_rate(tmp_path):
    path = _four_path(tmp_path)
    result = source_suppliers(
        PRODUCT, suppliers_path=path, exchange_rate=_rate()
    )
    assert result.comparison_mode == "single_currency"
    assert result.unified_currency == "CNY"
    assert result.exchange_rate is None
    assert all(item.converted_price is None for item in result.suppliers)


def test_spec_mismatch_keeps_grouped_even_with_traceable_rate(tmp_path):
    quotes = mixed_quotes()
    quotes[2]["spec"] = "3L"
    path = write_json(
        tmp_path, "spec_mismatch.json", supplier_payload({PRODUCT: quotes})
    )
    result = source_suppliers(
        PRODUCT, suppliers_path=path, exchange_rate=_rate()
    )
    assert result.comparison_mode == "grouped_by_currency"
    assert result.price_range is None
    assert result.exchange_rate is None
    explanation = " ".join(result.notes)
    assert "规格" in explanation or "计价单位" in explanation
    assert all(item.converted_price is None for item in result.suppliers)


def test_unit_mismatch_keeps_grouped_even_with_traceable_rate(tmp_path):
    quotes = mixed_quotes()
    quotes[4]["unit"] = "箱"
    path = write_json(
        tmp_path, "unit_mismatch.json", supplier_payload({PRODUCT: quotes})
    )
    result = source_suppliers(
        PRODUCT, suppliers_path=path, exchange_rate=_rate()
    )
    assert result.comparison_mode == "grouped_by_currency"
    assert result.price_range is None
    explanation = " ".join(result.notes)
    assert "规格" in explanation or "计价单位" in explanation


def test_spec_and_unit_comparison_ignores_case_and_surrounding_space(tmp_path):
    quotes = mixed_quotes()
    quotes[2]["spec"] = " 2l "
    quotes[2]["unit"] = " 件 "
    path = write_json(
        tmp_path, "normalized_spec.json", supplier_payload({PRODUCT: quotes})
    )
    result = source_suppliers(
        PRODUCT, suppliers_path=path, exchange_rate=_rate()
    )
    assert result.comparison_mode == "unified_currency"
    assert result.unified_currency == "USD"
    assert [item.converted_price for item in result.suppliers][:2] == [
        Decimal("3.99"),
        Decimal("4.20"),
    ]


def test_price_range_filter_without_rate_keeps_unconvertible_currency_group(tmp_path):
    path = _mixed_path(tmp_path)

    result = source_suppliers(
        PRODUCT,
        price_range=PriceRange("30.00", "50.00", "CNY"),
        suppliers_path=path,
    )

    groups = {group.currency: group for group in result.groups}
    assert result.comparison_mode == "grouped_by_currency"
    assert [item.price for item in groups["CNY"].suppliers] == [
        Decimal("31.00"),
        Decimal("35.00"),
        Decimal("42.00"),
    ]
    # 缺可追溯汇率时，USD 报价无法与 CNY 目标区间比较：保留原报价，不剔除也不混排。
    assert [item.price for item in groups["USD"].suppliers] == [
        Decimal("4.20"),
        Decimal("5.10"),
    ]
    explanation = " ".join(result.notes) + result.message
    assert "未按" in explanation or "无法" in explanation


def test_price_range_filter_with_rate_compares_in_target_currency(tmp_path):
    path = _mixed_path(tmp_path)

    result = source_suppliers(
        PRODUCT,
        price_range=PriceRange("3.00", "5.00", "USD"),
        suppliers_path=path,
        exchange_rate=_rate(),
    )

    assert result.comparison_mode == "unified_currency"
    assert result.unified_currency == "USD"
    assert [item.supplier_id for item in result.suppliers] == [
        "1688-S002",
        "ALI-S001",
        "1688-S004",
        "1688-S001",
    ]
    assert [item.converted_price for item in result.suppliers] == [
        Decimal("3.99"),
        Decimal("4.20"),
        Decimal("4.34"),
        Decimal("4.90"),
    ]
    assert result.price_range.currency == "USD"
    assert result.price_range.min == Decimal("3.99")
    assert result.price_range.max == Decimal("4.90")


def test_single_currency_filter_with_traceable_rate_records_exchange_rate(tmp_path):
    """D-3：仅 CNY 报价、目标区间为 USD 时汇率实际参与筛选，结果须留痕。"""
    path = _four_path(tmp_path)

    result = source_suppliers(
        PRODUCT,
        price_range=PriceRange("3.00", "5.00", "USD"),
        suppliers_path=path,
        exchange_rate=_rate(),
    )

    # 28.50→3.99、31.00→4.34、35.00→4.90 命中；42.00→5.88 超出。
    assert result.comparison_mode == "single_currency"
    assert result.unified_currency == "CNY"
    assert [item.supplier_id for item in result.suppliers] == [
        "1688-S002",
        "1688-S004",
        "1688-S001",
    ]
    assert result.price_range.currency == "CNY"
    assert result.price_range.min == Decimal("28.50")
    assert result.price_range.max == Decimal("35.00")
    assert all(item.converted_price is None for item in result.suppliers)

    fx = result.exchange_rate
    assert fx is not None
    assert fx.base == "CNY"
    assert fx.quote == "USD"
    assert fx.rate == Decimal("0.14")
    assert fx.source == FX_SOURCE
    assert fx.as_of == FX_DATE
    assert fx.direction == "1 CNY = 0.14 USD"

    explanation = " ".join(result.notes) + result.message
    assert FX_SOURCE in explanation
    assert FX_DATE in explanation
    assert "目标价格区间" in explanation

    payload = result.to_dict()
    assert payload["exchange_rate"]["source"] == FX_SOURCE
    assert payload["exchange_rate"]["as_of"] == FX_DATE
    assert payload["exchange_rate"]["rate"] == "0.14"
    assert payload["exchange_rate"]["direction"] == "1 CNY = 0.14 USD"


def test_single_currency_same_currency_filter_does_not_record_exchange_rate(tmp_path):
    path = _four_path(tmp_path)

    result = source_suppliers(
        PRODUCT,
        price_range=PriceRange("20.00", "50.00", "CNY"),
        suppliers_path=path,
        exchange_rate=_rate(),
    )

    assert result.comparison_mode == "single_currency"
    assert result.unified_currency == "CNY"
    assert result.exchange_rate is None
    assert FX_SOURCE not in " ".join(result.notes) + result.message


def test_grouped_result_filter_with_traceable_rate_records_exchange_rate(tmp_path):
    """D-3：汇率参与目标区间筛选但规格不一致而按币种分组时，结果同样留痕。"""
    quotes = mixed_quotes()
    quotes[2]["spec"] = "3L"
    path = write_json(
        tmp_path,
        "grouped_fx_filter.json",
        supplier_payload({PRODUCT: quotes}),
    )

    result = source_suppliers(
        PRODUCT,
        price_range=PriceRange("3.00", "5.00", "USD"),
        suppliers_path=path,
        exchange_rate=_rate(),
    )

    assert result.comparison_mode == "grouped_by_currency"
    assert result.cross_currency_ranking is False
    assert result.price_range is None
    groups = {group.currency: group for group in result.groups}
    assert [item.supplier_id for item in groups["CNY"].suppliers] == [
        "1688-S002",
        "1688-S004",
        "1688-S001",
    ]
    assert [item.supplier_id for item in groups["USD"].suppliers] == ["ALI-S001"]
    assert all(item.converted_price is None for item in result.suppliers)

    fx = result.exchange_rate
    assert fx is not None
    assert fx.base == "CNY"
    assert fx.quote == "USD"
    assert fx.rate == Decimal("0.14")
    assert fx.source == FX_SOURCE
    assert fx.as_of == FX_DATE
    assert fx.direction == "1 CNY = 0.14 USD"

    explanation = " ".join(result.notes) + result.message
    assert FX_SOURCE in explanation
    assert FX_DATE in explanation
    assert "目标价格区间" in explanation
    assert result.to_dict()["exchange_rate"]["source"] == FX_SOURCE


# ---------------------------------------------------------------------------
# 样本字段校验
# ---------------------------------------------------------------------------


def _bad_records():
    cases: list[tuple[str, dict]] = []

    def add(name: str, **overrides):
        cases.append((name, overrides))

    record = supplier_record()
    for field in ("name", "platform", "currency", "price", "spec", "unit",
                  "min_order_qty", "store_rating", "total_revenue",
                  "contact_info", "product_url"):
        missing = supplier_record()
        missing.pop(field)
        cases.append((f"missing_{field}", {"__record__": missing}))

    for field, value in (
        ("name", ""),
        ("name", "   "),
        ("platform", "Amazon"),
        ("currency", "USD"),
        ("spec", "   "),
        ("unit", "   "),
        ("min_order_qty", 0),
        ("min_order_qty", -1),
        ("min_order_qty", 1.5),
        ("min_order_qty", True),
        ("min_order_qty", "50"),
        ("store_rating", -1),
        ("store_rating", "abc"),
        ("store_rating", True),
        ("total_revenue", -1),
        ("total_revenue", "abc"),
        ("contact_info", ""),
        ("product_url", "   "),
        ("min_order_amount", "-1"),
        ("min_order_amount", "abc"),
        ("min_order_amount", True),
    ):
        record = supplier_record()
        record[field] = value
        cases.append((f"{field}_{value!r}", {"__record__": record}))
    return cases


@pytest.mark.parametrize("name, overrides", _bad_records())
def test_invalid_supplier_record_rejected_as_data_error(tmp_path, name, overrides):
    record = overrides.get("__record__")
    if record is None:
        record = supplier_record()
        record.update(overrides)
    path = write_json(
        tmp_path, f"bad_{name}.json", supplier_payload({PRODUCT: [record]})
    )
    with pytest.raises(SourcingDataError):
        source_suppliers(PRODUCT, suppliers_path=path)


def test_supplier_id_optional_and_min_order_amount_preserved(tmp_path):
    record = supplier_record(min_order_amount="500.00")
    record.pop("supplier_id")
    path = write_json(
        tmp_path, "optional_fields.json", supplier_payload({PRODUCT: [record]})
    )

    result = source_suppliers(PRODUCT, suppliers_path=path)

    assert result.suppliers[0].supplier_id is None
    assert result.suppliers[0].min_order_amount == Decimal("500.00")
    payload = result.suppliers[0].to_dict()
    assert payload["supplier_id"] is None
    assert payload["min_order_amount"] == "500.00"


# ---------------------------------------------------------------------------
# 不可变与序列化
# ---------------------------------------------------------------------------


def test_supplier_result_is_immutable_and_to_dict_returns_copies(tmp_path):
    path = _mixed_path(tmp_path)
    result = source_suppliers(PRODUCT, suppliers_path=path)

    with pytest.raises(FrozenInstanceError):
        result.confidence = "Low"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.suppliers[0].price = Decimal("1")  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.groups[0].price_range.min = None  # type: ignore[misc]
    with pytest.raises((TypeError, AttributeError)):
        result.groups.append(None)  # type: ignore[attr-defined]
    with pytest.raises((TypeError, AttributeError)):
        result.groups[0].suppliers.append(None)  # type: ignore[attr-defined]

    payload = result.to_dict()
    payload["suppliers"].clear()
    payload["groups"].clear()
    payload["notes"].append("篡改")
    assert len(result.suppliers) == 6
    assert len(result.groups) == 2
    assert "篡改" not in result.notes
