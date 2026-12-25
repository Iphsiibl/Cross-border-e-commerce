"""T-206 / FR-010 示例测算复算费用、利润与利润率（ACC-005）。"""

from decimal import Decimal
from fractions import Fraction

from research.margin import MarginStatus, estimate_margin
from research.score import score_profit
from margin_support import base_request


def test_q179_missing_storage_is_an_explicit_estimate_only_when_omitted():
    for example in (True, False):
        result = estimate_margin(**base_request(example=example))
        assert result.storage_fee == Decimal("0")
        assert any("仓储费" in note and "假设" in note and "0" in note
                   for note in result.annotations)
    actual = estimate_margin(**base_request(storage_fee="0"))
    assert not any("仓储费" in note for note in actual.annotations)


def test_q180_fee_table_source_is_traceable_even_in_partial_estimates():
    for shipping in (None, "0"):
        request = base_request(shipping_fee=shipping)
        result = estimate_margin(**request)
        assert result.fee_table_source == request["fee_table"].source
        assert result.fee_table_version == request["fee_table"].version


def test_acc005_example_profit_breakdown_matches_rates():
    result = estimate_margin(**base_request(example=True))

    assert result.status is MarginStatus.COMPLETE
    assert result.complete is True
    assert result.site == "US"
    assert result.currency == "USD"
    assert result.price == Decimal("29.99")
    assert result.cost == Decimal("8.50")
    assert result.commission == Decimal("4.4985")
    assert result.commission >= Decimal("0.30")
    assert result.fba_fee == Decimal("3.22")
    assert result.storage_fee == Decimal("0")
    assert result.shipping_fee == Decimal("0")
    assert result.tariff == Decimal("0")
    assert result.total_fees == Decimal("7.7185")
    assert result.net_profit == Decimal("13.7715")

    expected_margin = (
        Fraction(Decimal("13.7715")) / Fraction(Decimal("29.99")) * 100
    )
    assert abs(Fraction(result.profit_margin_percent) - expected_margin) < Fraction(
        1, 10**40
    )
    assert result.profit_margin_reason is None
    assert result.missing_fields == ()
    assert result.missing_reasons == ()
    assert result.supplement_request is None


def test_acc005_fee_table_markers_and_display_rounding():
    result = estimate_margin(**base_request(example=True))

    assert result.fee_table_version == "us-fba-2026.1"
    assert result.fee_effective_from == "2026-01-01"
    assert result.fee_effective_to == "2026-12-31"
    assert result.category == "家居厨房"
    assert result.size_tier == "小号标准"
    assert result.effective_on == "2026-06-01"

    display = result.display_values()
    assert display["售价"] == "29.99"
    assert display["成本"] == "8.50"
    assert display["佣金"] == "4.50"
    assert display["FBA 配送费"] == "3.22"
    assert display["仓储费"] == "0.00"
    assert display["运费"] == "0.00"
    assert display["关税"] == "0.00"
    assert display["总费用"] == "7.72"
    assert display["净利润"] == "13.77"
    assert display["利润率"] == "45.92%"


def test_acc005_example_and_commission_estimate_annotations():
    result = estimate_margin(**base_request(example=True))

    assert result.example_only is True
    assert "示例测算" in result.annotations
    assert "佣金 15% 为估算" in result.annotations
    assumption = [note for note in result.annotations if "假设" in note]
    assert assumption, result.annotations
    assert "29.99" in assumption[0]
    assert "8.50" in assumption[0]


def test_acc005_real_run_is_not_marked_example_but_keeps_commission_note():
    result = estimate_margin(**base_request(example=False))

    assert result.status is MarginStatus.COMPLETE
    assert result.example_only is False
    assert "示例测算" not in result.annotations
    assert "佣金 15% 为估算" in result.annotations
    assert result.commission == Decimal("4.4985")
    assert result.net_profit == Decimal("13.7715")


def test_acc005_example_result_does_not_enter_real_profit_score():
    result = estimate_margin(**base_request(example=True))

    profit = result.to_profit_input()
    assert profit.price == Decimal("29.99")
    assert profit.product_cost == Decimal("8.50")
    assert profit.commission == Decimal("4.4985")
    assert profit.fba_fee == Decimal("3.22")
    assert profit.storage_fee == Decimal("0")
    assert profit.shipping_fee == Decimal("0")
    assert profit.tariff == Decimal("0")
    assert profit.currency == "USD"
    assert profit.example_only is True

    scored = score_profit(profit)
    assert scored.score is None
    assert "示例" in scored.missing_reason


def test_acc005_real_result_can_enter_profit_score():
    result = estimate_margin(**base_request(example=False))
    scored = score_profit(result.to_profit_input())
    assert scored.score == Decimal("100")
    assert scored.missing_reason is None
