"""T-305 ACC-204：目标到仓日与可核实取消量的 7 天窗口选择。

依据：specs/assets/FR-019.yaml、FR-021.yaml、Q-025、ACC-204。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from fractions import Fraction

from replenish_support import make_request, standard_inventory, standard_rule
from supply.replenish import (
    ReplenishmentStatus,
    SalesWindow,
    calculate_replenishment,
)


def test_acc204_target_date_is_as_of_plus_lead_time():
    result = calculate_replenishment(make_request())

    assert result.calculation is not None
    assert result.calculation.as_of == date(2026, 9, 16)
    assert result.calculation.lead_time_days == 10
    assert result.calculation.target_date == date(2026, 9, 26)


def test_acc204_14_day_window_with_unknown_cancellations_falls_back_to_7_day():
    windows = (
        SalesWindow(14, qty_sold=280, qty_cancelled=None, is_promo=False),
        SalesWindow(7, qty_sold=300, qty_cancelled=50, is_promo=False),
    )
    request = make_request(
        sales_windows=windows,
        inventory=standard_inventory(
            sc_quantity_local_valid=0,
            product_valid_num=None,
            balances_available=None,
            fba=0,
            reserved=None,
            unavailable=None,
            pending_transfer=None,
            pending_inspection=None,
        ),
        shipments=(),
        rule=standard_rule(unit_cost=Decimal("1"), budget=Decimal("10000")),
    )

    result = calculate_replenishment(request)

    assert result.status is ReplenishmentStatus.OK
    calculation = result.calculation
    assert calculation is not None
    assert calculation.window_days == 7
    assert calculation.window_start == date(2026, 9, 9)
    assert calculation.window_end == date(2026, 9, 15)
    assert calculation.net_sales_qty == 250
    assert calculation.daily_avg == Fraction(250, 7)
    assert calculation.target_date == date(2026, 9, 26)
    assert calculation.target_stock == Fraction(250, 7) * 15
    # ceil(max(250/7*15, 50) / 12) * 12 = 45 * 12 = 540。
    assert calculation.suggested_qty == 540
