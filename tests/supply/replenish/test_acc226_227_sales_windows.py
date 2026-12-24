"""T-305 ACC-226、ACC-227：促销/取消清洗、回退与全窗无效停止。

依据：specs/assets/FR-019.yaml、Q-025、ACC-226、ACC-227、Q-071。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from replenish_support import (
    daily_window,
    make_request,
    standard_inventory,
    standard_rule,
    standard_windows,
    window_days_of,
)
from supply.replenish import (
    ReplenishmentStatus,
    SalesDay,
    SalesWindow,
    calculate_replenishment,
)
from supply.stops import StopReason


# ---------------------------------------------------------------------------
# ACC-226：促销整窗排除与日明细
# ---------------------------------------------------------------------------


def test_acc226_standard_30_day_window_promo_falls_back_to_14_day():
    windows = list(standard_windows())
    windows[2] = SalesWindow(
        30, qty_sold=630, qty_cancelled=30, is_promo=True
    )
    result = calculate_replenishment(make_request(sales_windows=tuple(windows)))

    assert result.status is ReplenishmentStatus.OK
    assert window_days_of(result) == 14
    calculation = result.calculation
    assert calculation is not None
    assert calculation.window_start == date(2026, 9, 2)
    assert calculation.window_end == date(2026, 9, 15)
    assert calculation.net_sales_qty == 280
    assert calculation.daily_avg == 20
    assert calculation.target_stock == 300
    assert calculation.net_gap == 230
    assert calculation.suggested_qty == 240


def test_acc226_only_7_and_3_day_windows_with_one_promo_day_selects_last_3_days():
    """09-09 至 09-15 销量 20,21,85,22,19,23,18，仅 09-11 促销，选末 3 天，日均 20。"""
    seven = daily_window(
        7,
        start=date(2026, 9, 9),
        rows=[
            (20, 0, False),
            (21, 0, False),
            (85, 0, True),
            (22, 0, False),
            (19, 0, False),
            (23, 0, False),
            (18, 0, False),
        ],
    )
    three = daily_window(
        3,
        start=date(2026, 9, 13),
        rows=[(19, 0, False), (23, 0, False), (18, 0, False)],
    )
    result = calculate_replenishment(
        make_request(sales_windows=(seven, three))
    )

    assert result.status is ReplenishmentStatus.OK
    assert window_days_of(result) == 3
    calculation = result.calculation
    assert calculation is not None
    assert calculation.window_start == date(2026, 9, 13)
    assert calculation.window_end == date(2026, 9, 15)
    assert calculation.net_sales_qty == 60
    assert calculation.daily_avg == Fraction(20, 1)


def test_promo_on_any_daily_row_excludes_whole_window():
    seven = daily_window(
        7,
        start=date(2026, 9, 9),
        rows=[(10, 0, False)] * 6 + [(10, 0, True)],
    )
    three = daily_window(
        3,
        start=date(2026, 9, 13),
        rows=[(10, 0, False)] * 3,
    )
    result = calculate_replenishment(make_request(sales_windows=(seven, three)))

    assert window_days_of(result) == 3
    assert result.calculation is not None
    assert result.calculation.daily_avg == 10


# ---------------------------------------------------------------------------
# ACC-227：净额口径、回退与零销量/全窗无效
# ---------------------------------------------------------------------------


def test_acc227_30_day_already_net_600_still_gives_daily_avg_20():
    """来源已净扣时直接使用净额，不重复扣取消；已给 qty_cancelled 也不二次扣除。"""
    window = SalesWindow(
        30,
        qty_sold=600,
        qty_cancelled=30,
        is_promo=False,
        net_basis=True,
    )
    result = calculate_replenishment(make_request(sales_windows=(window,)))

    assert result.status is ReplenishmentStatus.OK
    calculation = result.calculation
    assert calculation is not None
    assert calculation.sales_basis == "already_net"
    assert calculation.net_sales_qty == 600
    assert calculation.daily_avg == 20
    assert calculation.suggested_qty == 240


def _missing_one_day_30_days() -> tuple[SalesDay, ...]:
    start = date(2026, 8, 17)
    days = []
    for index in range(30):
        day = date.fromordinal(start.toordinal() + index)
        if day == date(2026, 9, 1):
            continue
        days.append(SalesDay(day, 21, 0, False))
    return tuple(days)


@pytest.mark.parametrize(
    "invalid_long_window",
    [
        pytest.param(
            SalesWindow(30, qty_sold=630, qty_cancelled=None, is_promo=False),
            id="cancel-unknown",
        ),
        pytest.param(
            SalesWindow(30, qty_sold=630, qty_cancelled=631, is_promo=False),
            id="cancel-exceeds-sales",
        ),
        pytest.param(
            SalesWindow(30, qty_sold=-1, qty_cancelled=0, is_promo=False),
            id="negative-sales",
        ),
        pytest.param(
            SalesWindow(30, days=_missing_one_day_30_days()),
            id="missing-day",
        ),
        pytest.param(
            SalesWindow(30, qty_sold=630, qty_cancelled=30, is_promo=None),
            id="promo-unknown",
        ),
        pytest.param(
            SalesWindow(30, complete=False, qty_sold=630, qty_cancelled=30),
            id="incomplete",
        ),
        pytest.param(
            SalesWindow(30, is_promo=False),
            id="missing-quantities",
        ),
    ],
)
def test_acc227_invalid_long_window_falls_back_to_valid_short_window(
    invalid_long_window,
):
    valid_short = SalesWindow(14, qty_sold=294, qty_cancelled=14, is_promo=False)
    result = calculate_replenishment(
        make_request(sales_windows=(invalid_long_window, valid_short))
    )

    assert result.status is ReplenishmentStatus.OK
    assert window_days_of(result) == 14
    assert result.calculation is not None
    assert result.calculation.daily_avg == 20


def test_acc227_explicit_zero_sales_days_are_retained():
    seven = daily_window(
        7,
        start=date(2026, 9, 9),
        rows=[
            (0, 0, False),
            (0, 0, False),
            (0, 0, False),
            (0, 0, False),
            (0, 0, False),
            (0, 0, False),
            (14, 0, False),
        ],
    )
    request = make_request(
        sales_windows=(seven,),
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
        rule=standard_rule(unit_cost=Decimal("1")),
    )
    result = calculate_replenishment(request)

    assert result.status is ReplenishmentStatus.OK
    assert window_days_of(result) == 7
    assert result.calculation is not None
    assert result.calculation.net_sales_qty == 14
    assert result.calculation.daily_avg == 2


def test_dataclass_window_with_omitted_promo_is_unknown_not_false():
    """省略 is_promo 与 mapping 缺键一致：不能推定非促销，全部不可核实时 missing_sales。"""
    window = SalesWindow(30, qty_sold=630, qty_cancelled=30)
    result = calculate_replenishment(make_request(sales_windows=(window,)))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.MISSING_SALES
    assert result.calculation is None


def test_dataclass_window_with_omitted_promo_falls_back_to_valid_short_window():
    """省略促销标识的 30 天窗口被排除，回退到显式确认无促销的 14 天窗口。"""
    unknown_long = SalesWindow(30, qty_sold=630, qty_cancelled=30)
    valid_short = SalesWindow(14, qty_sold=294, qty_cancelled=14, is_promo=False)
    result = calculate_replenishment(
        make_request(sales_windows=(unknown_long, valid_short))
    )

    assert result.status is ReplenishmentStatus.OK
    assert window_days_of(result) == 14


def test_dataclass_window_with_explicit_none_promo_is_unknown_and_rejected():
    window = SalesWindow(30, qty_sold=630, qty_cancelled=30, is_promo=None)
    result = calculate_replenishment(make_request(sales_windows=(window,)))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.MISSING_SALES
    assert result.calculation is None


def test_dataclass_window_with_explicit_false_promo_is_confirmed_non_promo():
    window = SalesWindow(30, qty_sold=630, qty_cancelled=30, is_promo=False)
    result = calculate_replenishment(make_request(sales_windows=(window,)))

    assert result.status is ReplenishmentStatus.OK
    assert window_days_of(result) == 30
    assert result.calculation is not None
    assert result.calculation.daily_avg == 20


def test_mapping_window_without_promo_key_is_unknown_and_rejected_like_dataclass():
    mapping = {"window_days": 30, "qty_sold": 630, "qty_cancelled": 30}
    result = calculate_replenishment(make_request(sales_windows=(mapping,)))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.MISSING_SALES
    assert result.calculation is None


def test_acc227_all_windows_invalid_stops_missing_sales_without_order():
    windows = (
        SalesWindow(30, qty_sold=630, qty_cancelled=None, is_promo=False),
        SalesWindow(14, qty_sold=280, qty_cancelled=14, is_promo=True),
    )
    result = calculate_replenishment(make_request(sales_windows=windows))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stopped is True
    assert result.stop_reason is StopReason.MISSING_SALES
    assert result.stop_reason == "missing_sales"
    assert result.other_reasons == ()
    assert result.calculation is None
    assert result.approval_route is None
    assert result.draft_created is False
    assert result.message is not None
    assert "销量窗口" in result.message
    assert "missing_sales" in result.message


@pytest.mark.parametrize(
    "malformed",
    [123, "ok", {"a": 1}, {"window_days": 30}, None, [], (), ["ok"], [123]],
)
def test_q071_malformed_sales_window_data_is_cleaned_to_missing_sales(malformed):
    result = calculate_replenishment(make_request(sales_windows=malformed))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.MISSING_SALES
    assert result.calculation is None
    assert result.draft_created is False


def test_sales_window_daily_detail_rejects_aggregate_mismatch():
    seven = daily_window(
        7,
        start=date(2026, 9, 9),
        rows=[(10, 0, False)] * 7,
    )
    mismatched = SalesWindow(
        7, qty_sold=999, qty_cancelled=0, is_promo=False, days=seven.days
    )
    valid = SalesWindow(3, qty_sold=60, qty_cancelled=0, is_promo=False)
    result = calculate_replenishment(
        make_request(sales_windows=(mismatched, valid))
    )

    assert window_days_of(result) == 3
    assert result.calculation is not None
    assert result.calculation.daily_avg == 20
