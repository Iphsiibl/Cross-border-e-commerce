"""T-207 / FR-012 供应链维度原始指标计分（ACC-136）。"""

from decimal import Decimal

import pytest

from research.score import (
    InvalidScoreInput,
    SupplierQuote,
    SupplyRequirement,
    SupplySearchResult,
    score_supply_chain,
)
from score_support import REQUIREMENT, acc136_supply_result, valid_quote


def test_acc136_two_counted_suppliers_score_50():
    result = score_supply_chain(acc136_supply_result(), REQUIREMENT)
    assert result.dimension == "supply_chain"
    assert result.raw_value == Decimal("2")
    assert result.score == Decimal("50")
    assert result.missing_reason is None
    details = dict(result.details)
    assert details["valid_suppliers"] == 2
    assert details["duplicates_ignored"] >= 1


@pytest.mark.parametrize(
    "count, expected",
    [
        (0, "0"),
        (1, "30"),
        (3, "70"),
        (4, "80"),
        (5, "80"),
        (6, "90"),
        (7, "90"),
        (8, "100"),
    ],
)
def test_acc136_valid_supplier_count_bands(count, expected):
    quotes = tuple(valid_quote(f"S{index}") for index in range(count))
    result = score_supply_chain(
        SupplySearchResult(quotes=quotes), REQUIREMENT
    )
    assert result.raw_value == Decimal(count)
    assert result.score == Decimal(expected)
    assert result.missing_reason is None


def test_acc136_query_failure_is_missing_score():
    result = score_supply_chain(
        SupplySearchResult(
            quotes=(valid_quote("A"),),
            query_succeeded=False,
            reason="timeout",
        ),
        REQUIREMENT,
    )
    assert result.score is None
    assert result.raw_value is None
    assert "查询失败" in result.missing_reason


def test_acc136_undetermined_validity_is_missing_score():
    result = score_supply_chain(
        SupplySearchResult(quotes=(), validity_determined=False),
        REQUIREMENT,
    )
    assert result.score is None
    assert result.missing_reason


def test_acc136_none_result_is_missing_score():
    result = score_supply_chain(None, REQUIREMENT)
    assert result.score is None
    assert "缺失" in result.missing_reason
    without_requirement = score_supply_chain(None, None)
    assert without_requirement.score is None
    assert "缺失" in without_requirement.missing_reason


def test_acc136_erp_quote_requires_enabled_and_valid():
    ok = valid_quote("ERP1", source="erp", enabled=True, valid=True)
    accepted = score_supply_chain(
        SupplySearchResult(quotes=(ok,)), REQUIREMENT
    )
    assert accepted.raw_value == Decimal("1")

    for overrides in (
        dict(enabled=None, valid=True),
        dict(enabled=True, valid=None),
        dict(enabled=False, valid=True),
        dict(enabled=True, valid=False),
    ):
        quote = valid_quote("ERP2", source="erp", **overrides)
        result = score_supply_chain(
            SupplySearchResult(quotes=(quote,)), REQUIREMENT
        )
        assert result.raw_value == Decimal("0")
        assert result.score == Decimal("0")
        assert result.missing_reason is None


def test_acc136_external_quote_does_not_require_erp_fields():
    quote = valid_quote(
        "EXT",
        source="external",
        enabled=None,
        valid=None,
        compliant=None,
    )
    result = score_supply_chain(
        SupplySearchResult(quotes=(quote,)), REQUIREMENT
    )
    assert result.raw_value == Decimal("1")
    assert dict(result.details)["external_pending_review"] == 1


def test_acc136_explicitly_noncompliant_excluded_for_any_source():
    external = valid_quote("X1", source="external", compliant=False)
    assert (
        score_supply_chain(
            SupplySearchResult(quotes=(external,)), REQUIREMENT
        ).raw_value
        == Decimal("0")
    )
    erp = valid_quote(
        "X2", source="erp", enabled=True, valid=True, compliant=False
    )
    assert (
        score_supply_chain(
            SupplySearchResult(quotes=(erp,)), REQUIREMENT
        ).raw_value
        == Decimal("0")
    )


def test_acc136_cross_currency_requires_conversion_basis_and_target_price():
    ok = valid_quote(
        "FX1",
        currency="CNY",
        unit_price=Decimal("60"),
        fx_rate_to_target=Decimal("0.14"),
        fx_source="订单保存汇率",
        fx_date="2026-12-01",
    )
    assert (
        score_supply_chain(
            SupplySearchResult(quotes=(ok,)), REQUIREMENT
        ).raw_value
        == Decimal("1")
    )

    missing_basis = (
        valid_quote("FX2", currency="CNY", unit_price=Decimal("60")),
        valid_quote(
            "FX3",
            currency="CNY",
            unit_price=Decimal("60"),
            fx_rate_to_target=Decimal("0.14"),
            fx_source=None,
            fx_date="2026-12-01",
        ),
        valid_quote(
            "FX4",
            currency="CNY",
            unit_price=Decimal("60"),
            fx_rate_to_target=Decimal("0.14"),
            fx_source="订单保存汇率",
            fx_date=None,
        ),
    )
    assert (
        score_supply_chain(
            SupplySearchResult(quotes=missing_basis), REQUIREMENT
        ).raw_value
        == Decimal("0")
    )

    overpriced_after_conversion = valid_quote(
        "FX5",
        currency="CNY",
        unit_price=Decimal("60"),
        fx_rate_to_target=Decimal("0.2"),  # 12 USD > 目标价 10 USD
        fx_source="订单保存汇率",
        fx_date="2026-12-01",
    )
    assert (
        score_supply_chain(
            SupplySearchResult(quotes=(overpriced_after_conversion,)),
            REQUIREMENT,
        ).raw_value
        == Decimal("0")
    )


def test_acc136_eligibility_filters():
    ineligible = (
        valid_quote("M1", product_name="其他产品"),
        valid_quote("M2", spec="1L"),
        valid_quote("M3", unit_price=Decimal("0")),
        valid_quote("M4", unit_price=Decimal("-1")),
        valid_quote("M5", currency=None),
        valid_quote("M6", moq=101),
        valid_quote("M7", min_order_amount=Decimal("900")),
        valid_quote("M8", valid=False),
        valid_quote(None, supplier_name=None),
    )
    result = score_supply_chain(
        SupplySearchResult(quotes=ineligible), REQUIREMENT
    )
    assert result.raw_value == Decimal("0")
    assert result.score == Decimal("0")
    assert result.missing_reason is None


def test_acc136_min_order_amount_equal_boundary_is_allowed():
    quote = valid_quote("B1", min_order_amount=Decimal("800"))
    result = score_supply_chain(
        SupplySearchResult(quotes=(quote,)), REQUIREMENT
    )
    assert result.raw_value == Decimal("1")


def test_acc136_duplicate_supplier_filter_then_dedupe_counts_once():
    quotes = (
        valid_quote("S1", unit_price=Decimal("12")),  # 超价，剔除
        valid_quote("S1"),  # 同一供应商的有效报价
    )
    result = score_supply_chain(
        SupplySearchResult(quotes=quotes), REQUIREMENT
    )
    assert result.raw_value == Decimal("1")

    by_name = (
        valid_quote(None, supplier_name="Same Supplier"),
        valid_quote(None, supplier_name=" same supplier "),
    )
    result_name = score_supply_chain(
        SupplySearchResult(quotes=by_name), REQUIREMENT
    )
    assert result_name.raw_value == Decimal("1")


def test_acc136_accepts_plain_quote_sequence():
    result = score_supply_chain([valid_quote("A"), valid_quote("B")], REQUIREMENT)
    assert result.raw_value == Decimal("2")
    assert result.score == Decimal("50")


@pytest.mark.parametrize(
    "quote",
    [
        valid_quote("S1", unit_price="abc"),
        valid_quote("S1", unit_price=8.5),
        valid_quote("S1", moq="abc"),
        valid_quote("S1", source="unknown"),
    ],
)
def test_acc136_invalid_quote_input_rejected(quote):
    with pytest.raises(InvalidScoreInput):
        score_supply_chain(
            SupplySearchResult(quotes=(quote,)), REQUIREMENT
        )


def test_acc136_invalid_requirement_rejected():
    with pytest.raises(InvalidScoreInput):
        score_supply_chain(
            SupplySearchResult(),
            SupplyRequirement(
                product_name="x",
                spec="y",
                target_price=Decimal("10"),
                quantity=0,
            ),
        )
    with pytest.raises(InvalidScoreInput):
        score_supply_chain(
            SupplySearchResult(),
            SupplyRequirement(
                product_name="x",
                spec="y",
                target_price=Decimal("-1"),
                quantity=10,
            ),
        )
    with pytest.raises(InvalidScoreInput):
        score_supply_chain(SupplySearchResult(), None)


def test_supplier_quote_is_immutable():
    quote = valid_quote("A")
    from dataclasses import FrozenInstanceError

    with pytest.raises(FrozenInstanceError):
        quote.unit_price = Decimal("1")
