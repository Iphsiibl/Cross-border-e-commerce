"""T-206 / FR-010 只读测算的重复调用与并发一致性。"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from research.margin import MarginStatus, estimate_margin
from margin_support import base_request, us_fee_table


def _references():
    table = us_fee_table()
    return {
        "example": estimate_margin(**base_request(fee_table=table, example=True)),
        "complete": estimate_margin(**base_request(fee_table=table, example=False)),
        "zero_price": estimate_margin(
            **base_request(
                fee_table=table, price="0", cost="8.50", example=False
            )
        ),
        "missing_tier": estimate_margin(
            **base_request(
                fee_table=table,
                price="10.00",
                cost="3.00",
                size_tier="大件超尺寸",
                example=False,
            )
        ),
        "needs_input": estimate_margin(
            **base_request(fee_table=table, price=None, cost="8.50", example=False)
        ),
    }


def test_repeated_calls_are_identical():
    reference = _references()
    for _ in range(5):
        assert _references() == reference


def test_concurrent_mixed_requests_do_not_share_state():
    references = _references()
    table = us_fee_table()

    def run(index: int):
        kind = index % 5
        if kind == 0:
            return "example", estimate_margin(
                **base_request(fee_table=table, example=True)
            )
        if kind == 1:
            return "complete", estimate_margin(
                **base_request(fee_table=table, example=False)
            )
        if kind == 2:
            return "zero_price", estimate_margin(
                **base_request(
                    fee_table=table, price="0", cost="8.50", example=False
                )
            )
        if kind == 3:
            return "missing_tier", estimate_margin(
                **base_request(
                    fee_table=table,
                    price="10.00",
                    cost="3.00",
                    size_tier="大件超尺寸",
                    example=False,
                )
            )
        return "needs_input", estimate_margin(
            **base_request(fee_table=table, price=None, cost="8.50", example=False)
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(40)))

    for kind, result in outcomes:
        assert result == references[kind]

    assert references["example"].status is MarginStatus.COMPLETE
    assert references["example"].example_only is True
    assert references["complete"].example_only is False
    assert references["zero_price"].profit_margin_percent is None
    assert references["missing_tier"].fba_fee is None
    assert references["needs_input"].status is MarginStatus.NEEDS_INPUT


def test_concurrent_calls_with_different_prices_keep_their_own_values():
    table = us_fee_table()

    def run(index: int):
        price = Decimal(index + 1) * Decimal("10.00")
        return price, estimate_margin(
            **base_request(
                fee_table=table,
                price=price,
                cost="5.00",
                shipping_fee="0",
                tax_rate="0",
                example=False,
            )
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(24)))

    for price, result in outcomes:
        assert result.price == price
        assert result.commission == price * Decimal("0.15")
        assert result.net_profit == price - Decimal("5.00") - price * Decimal("0.15") - Decimal("3.22")
