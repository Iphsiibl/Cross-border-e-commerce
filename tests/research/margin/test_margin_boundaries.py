"""T-206 / FR-010 边界、非法输入、费率表校验与不可变结果。"""

from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal

import pytest

from research.margin import (
    FbaFeeEntry,
    FbaFeeTable,
    InvalidMarginInput,
    MarginStatus,
    SIZE_TIERS,
    estimate_margin,
)
from margin_support import base_request, us_fee_table


def _entry(**overrides):
    data = {
        "site": "US",
        "category": "家居厨房",
        "size_tier": "小号标准",
        "effective_from": "2026-01-01",
        "effective_to": "2026-12-31",
        "fulfillment_fee": "3.22",
    }
    data.update(overrides)
    return FbaFeeEntry(**data)


def _table(entries, **overrides):
    data = {"version": "us-fba-2026.1", "entries": entries}
    data.update(overrides)
    return FbaFeeTable(**data)


def test_minimum_commission_boundary_around_2_usd():
    for price, expected in (
        ("1.99", Decimal("0.30")),
        ("2.00", Decimal("0.30")),
        ("2.01", Decimal("0.3015")),
    ):
        result = estimate_margin(
            **base_request(
                price=price, cost="0", shipping_fee="0", tax_rate="0", example=False
            )
        )
        assert result.status is MarginStatus.COMPLETE
        assert result.commission == expected
        assert result.commission == max(
            Decimal(price) * Decimal("0.15"), Decimal("0.30")
        )


def test_custom_commission_rate_and_minimum_override():
    result = estimate_margin(
        **base_request(
            price="100",
            cost="50",
            shipping_fee="0",
            tax_rate="0",
            commission_rate="0.08",
            example=False,
        )
    )
    assert result.commission == Decimal("8")
    assert result.total_fees == Decimal("11.22")
    assert result.net_profit == Decimal("38.78")
    assert result.profit_margin_percent == Decimal("38.78")
    assert "佣金 15% 为估算" not in result.annotations

    minimum = estimate_margin(
        **base_request(
            price="1.50",
            cost="0",
            shipping_fee="0",
            tax_rate="0",
            minimum_commission="0.50",
            example=False,
        )
    )
    assert minimum.commission == Decimal("0.50")


def test_tariff_shipping_and_storage_are_included_in_total_and_net_profit():
    result = estimate_margin(
        **base_request(
            price="50.00",
            cost="10.00",
            size_tier="大号标准",
            shipping_fee="4.25",
            tax_rate="0.10",
            storage_fee="1.20",
            example=False,
        )
    )

    assert result.status is MarginStatus.COMPLETE
    assert result.commission == Decimal("7.50")
    assert result.fba_fee == Decimal("5.68")
    assert result.storage_fee == Decimal("1.20")
    assert result.shipping_fee == Decimal("4.25")
    assert result.tariff == Decimal("1.00")
    assert result.total_fees == Decimal("19.63")
    assert result.net_profit == Decimal("20.37")
    assert result.profit_margin_percent == Decimal("40.74")
    assert result.display_values()["总费用"] == "19.63"
    assert result.display_values()["关税"] == "1.00"
    assert result.display_values()["利润率"] == "40.74%"


def test_storage_fee_defaults_to_zero_when_omitted():
    request = base_request(example=False)
    request.pop("storage_fee", None)
    result = estimate_margin(**request)
    assert result.storage_fee == Decimal("0")
    assert result.status is MarginStatus.COMPLETE


def test_zero_cost_is_valid_input():
    result = estimate_margin(
        **base_request(
            price="10.00", cost="0", shipping_fee="0", tax_rate="0", example=False
        )
    )
    assert result.status is MarginStatus.COMPLETE
    assert result.cost == Decimal("0")
    assert result.tariff == Decimal("0")
    assert result.commission == Decimal("1.50")
    assert result.net_profit == Decimal("5.28")


def test_missing_shipping_or_tax_reports_missing_without_zero_fee():
    missing_shipping = estimate_margin(
        **base_request(
            price="10.00", cost="3.00", shipping_fee=None, example=False
        )
    )
    assert missing_shipping.status is MarginStatus.INCOMPLETE
    assert missing_shipping.shipping_fee is None
    assert missing_shipping.total_fees is None
    assert missing_shipping.net_profit is None
    assert missing_shipping.profit_margin_percent is None
    assert "运费" in missing_shipping.missing_fields
    assert any("运费" in reason and "0" in reason for reason in missing_shipping.missing_reasons)
    assert missing_shipping.fba_fee == Decimal("3.22")
    assert missing_shipping.commission == Decimal("1.50")

    missing_tax = estimate_margin(
        **base_request(price="10.00", cost="3.00", tax_rate=None, example=False)
    )
    assert missing_tax.status is MarginStatus.INCOMPLETE
    assert missing_tax.tariff is None
    assert missing_tax.total_fees is None
    assert missing_tax.net_profit is None
    assert missing_tax.profit_margin_percent is None
    assert "税率" in missing_tax.missing_fields
    assert missing_tax.shipping_fee == Decimal("0")


def test_display_rounding_is_round_half_up_two_decimals():
    table = _table(
        (
            _entry(fulfillment_fee="1.5005"),
        )
    )
    result = estimate_margin(
        **base_request(
            price="10.03",
            cost="0",
            shipping_fee="0",
            tax_rate="0",
            fee_table=table,
            example=False,
        )
    )
    assert result.commission == Decimal("1.5045")
    assert result.total_fees == Decimal("3.005")
    assert result.net_profit == Decimal("7.025")
    display = result.display_values()
    assert display["总费用"] == "3.01"
    assert display["净利润"] == "7.03"


@pytest.mark.parametrize(
    "field, value",
    [
        ("price", "-1"),
        ("cost", "-0.01"),
        ("shipping_fee", "-1"),
        ("storage_fee", "-0.01"),
        ("tax_rate", "-0.1"),
        ("commission_rate", "-0.01"),
        ("commission_rate", "1.01"),
        ("minimum_commission", "-0.01"),
        ("weight", "-1"),
    ],
)
def test_negative_or_out_of_range_amounts_are_rejected(field, value):
    with pytest.raises(InvalidMarginInput):
        estimate_margin(**base_request(**{field: value, "example": False}))


@pytest.mark.parametrize(
    "field, value",
    [
        ("price", 29.99),
        ("cost", 8.5),
        ("shipping_fee", 0.0),
        ("tax_rate", 0.0),
        ("price", True),
        ("cost", False),
        ("price", "NaN"),
        ("price", "Infinity"),
        ("price", "abc"),
        ("price", object()),
        ("size_tier", 123),
        ("category", 456),
        ("weight", 1.2),
        ("dimensions", 12),
        ("weight", True),
    ],
)
def test_strict_decimal_and_text_inputs_reject_float_bool_and_malformed(field, value):
    with pytest.raises(InvalidMarginInput):
        estimate_margin(**base_request(**{field: value, "example": False}))


def test_example_flag_must_be_bool():
    for bad in ("yes", 1, 0, None):
        with pytest.raises(InvalidMarginInput):
            estimate_margin(**base_request(example=bad))


def test_site_and_currency_limited_to_us_usd():
    for site in ("UK", "DE", "JP", "CA", "uk"):
        with pytest.raises(InvalidMarginInput):
            estimate_margin(**base_request(site=site, example=False))
    for currency in ("CNY", "GBP", "EUR", "JPY", "CAD"):
        with pytest.raises(InvalidMarginInput):
            estimate_margin(**base_request(currency=currency, example=False))

    defaulted = estimate_margin(**base_request(example=False))
    assert defaulted.site == "US"
    assert defaulted.currency == "USD"

    normalized = estimate_margin(
        **base_request(site=" us ", currency=" usd ", example=False)
    )
    assert normalized.site == "US"
    assert normalized.currency == "USD"


def test_effective_on_required_and_parsed_when_lookup_needed():
    request = base_request(example=False)
    request.pop("effective_on")
    with pytest.raises(InvalidMarginInput):
        estimate_margin(**request)
    for bad in ("2026-02-30", "2026-6-1", "20260101", "abc"):
        with pytest.raises(InvalidMarginInput):
            estimate_margin(**base_request(effective_on=bad, example=False))
    result = estimate_margin(
        **base_request(effective_on=date(2026, 6, 1), example=False)
    )
    assert result.effective_on == "2026-06-01"


def test_fee_entry_and_table_validation():
    with pytest.raises(InvalidMarginInput):
        _entry(fulfillment_fee="-1")
    with pytest.raises(InvalidMarginInput):
        _entry(fulfillment_fee=3.22)
    with pytest.raises(InvalidMarginInput):
        _entry(fulfillment_fee=True)
    for bad_text in ("", "   ", None):
        with pytest.raises(InvalidMarginInput):
            _entry(site=bad_text)
        with pytest.raises(InvalidMarginInput):
            _entry(category=bad_text)
        with pytest.raises(InvalidMarginInput):
            _entry(size_tier=bad_text)
    with pytest.raises(InvalidMarginInput):
        _entry(size_tier="特大件")
    for bad_date in ("2026-13-01", "2026-02-30", "2026-1-1", "", None):
        with pytest.raises(InvalidMarginInput):
            _entry(effective_from=bad_date)
        with pytest.raises(InvalidMarginInput):
            _entry(effective_to=bad_date)
    with pytest.raises(InvalidMarginInput):
        _entry(effective_from="2027-01-01", effective_to="2026-12-31")

    with pytest.raises(InvalidMarginInput):
        _table(())
    with pytest.raises(InvalidMarginInput):
        _table((_entry(),), version="  ")
    with pytest.raises(InvalidMarginInput):
        _table((_entry(),), version=None)
    with pytest.raises(InvalidMarginInput):
        _table(("not-an-entry",))
    with pytest.raises(InvalidMarginInput):
        _table((_entry(), "not-an-entry"))
    with pytest.raises(InvalidMarginInput):
        _table(_entry())
    table = _table([_entry()])
    assert isinstance(table.entries, tuple)
    assert table.entries[0].fulfillment_fee == Decimal("3.22")


def test_overlapping_entries_for_same_site_category_and_tier_are_rejected():
    first = _entry(effective_from="2026-01-01", effective_to="2026-06-30")
    overlap = _entry(effective_from="2026-06-30", effective_to="2026-12-31")
    with pytest.raises(InvalidMarginInput):
        _table((first, overlap))

    adjacent = _entry(effective_from="2026-07-01", effective_to="2026-12-31")
    table = _table((first, adjacent))
    assert len(table.entries) == 2

    other_tier = _entry(
        size_tier="大号标准",
        effective_from="2026-01-01",
        effective_to="2026-12-31",
    )
    assert len(_table((first, other_tier)).entries) == 2


def test_constant_size_tiers_match_fr010():
    assert SIZE_TIERS == ("小号标准", "大号标准", "大件超尺寸")


def test_optional_weight_and_dimensions_are_recorded_without_affecting_fees():
    result = estimate_margin(
        **base_request(weight="1.25", dimensions="20x15x5 cm", example=False)
    )
    assert result.weight == Decimal("1.25")
    assert result.dimensions == "20x15x5 cm"
    assert result.fba_fee == Decimal("3.22")
    assert result.net_profit == Decimal("13.7715")


def test_result_models_are_immutable():
    table = us_fee_table()
    result = estimate_margin(**base_request(example=True))
    with pytest.raises(FrozenInstanceError):
        result.net_profit = Decimal("1")
    with pytest.raises(FrozenInstanceError):
        result.annotations = ()
    with pytest.raises(FrozenInstanceError):
        table.version = "v2"
    with pytest.raises(FrozenInstanceError):
        table.entries[0].fulfillment_fee = Decimal("1")
    assert isinstance(result.missing_fields, tuple)
    assert isinstance(result.missing_reasons, tuple)
    assert isinstance(result.annotations, tuple)


def test_to_profit_input_target_margin_override_and_non_example_flag():
    result = estimate_margin(**base_request(example=False))
    default_input = result.to_profit_input()
    assert default_input.target_margin_percent == Decimal("25")
    assert default_input.example_only is False

    custom = result.to_profit_input(target_margin_percent=Decimal("30"))
    assert custom.target_margin_percent == Decimal("30")
    assert custom.price == Decimal("29.99")
    assert custom.commission == Decimal("4.4985")


def test_incomplete_result_display_keeps_computable_items_only():
    result = estimate_margin(
        **base_request(
            price="10.00",
            cost="3.00",
            shipping_fee="0",
            tax_rate="0",
            size_tier="大件超尺寸",
            example=False,
        )
    )
    display = result.display_values()
    assert display["售价"] == "10.00"
    assert display["成本"] == "3.00"
    assert display["佣金"] == "1.50"
    assert display["仓储费"] == "0.00"
    assert display["运费"] == "0.00"
    assert display["关税"] == "0.00"
    assert display["FBA 配送费"] is None
    assert display["总费用"] is None
    assert display["净利润"] is None
    assert display["利润率"] is None
