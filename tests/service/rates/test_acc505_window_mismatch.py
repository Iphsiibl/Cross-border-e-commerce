"""T-503 / FR-076 窗口错位拒绝计算（ACC-505）。

依据：FR-076 rules「分子分母口径与窗口一致（RET-001）」与 ACC-505：
退货窗口 2026-09-01 至 2026-09-30 而履约窗口为 2026-09-15 至 2026-10-14 时，
输出提示口径不一致并拒绝给出退货率，不以现有履约数作分母。
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from service.rates import UNKNOWN_MARK, TimeWindow, calculate_return_rate
from rates_support import SHIFTED_FULFILLMENT, jia_request


def test_acc505_mismatched_windows_refuse_rate_and_warn():
    """退货窗口 09-01～09-30 与履约窗口 09-15～10-14 错位 → 提示口径不一致并拒绝计算。"""
    request = jia_request(
        returned_qty=10,
        fulfilled_qty=200,
        return_window=TimeWindow(date(2026, 9, 1), date(2026, 9, 30)),
        fulfillment_window=SHIFTED_FULFILLMENT,
    )
    result = calculate_return_rate(request)

    assert result.window_mismatch is True
    assert result.return_rate is None
    assert result.return_rate_display is None
    assert result.return_rate_mark == UNKNOWN_MARK
    assert result.unknown is True
    assert result.confidence == "未知"
    assert result.low_confidence is False
    assert result.window is None
    joined = "；".join(result.reasons)
    assert "口径不一致" in joined
    assert "2026-09-01" in joined and "2026-09-30" in joined
    assert "2026-09-15" in joined and "2026-10-14" in joined
    assert "拒绝给出退货率" in joined
    assert "不以现有履约数作分母" in joined


def test_acc505_refuses_even_though_fulfillment_could_yield_a_rate():
    """即使现有履约数 200 可算出 5%，窗口错位也绝不输出 5%、0 或 0%。"""
    request = jia_request(
        return_window=TimeWindow(date(2026, 9, 1), date(2026, 9, 30)),
        fulfillment_window=SHIFTED_FULFILLMENT,
    )
    result = calculate_return_rate(request)

    assert result.return_rate is None
    assert result.return_rate != Decimal("0.05")
    payload = result.to_dict()
    assert payload["return_rate"] == "未知"
    assert payload["window"] is None
    assert payload["window_mismatch"] is True
    assert payload["returned_qty"] == 10
    assert payload["fulfilled_qty"] == 200
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "5.00%" not in serialized
    assert "5%" not in serialized
    assert "0%" not in serialized


def test_acc505_any_window_difference_is_mismatch():
    """窗口任意一端相差一天也视为口径不一致。"""
    base = TimeWindow(date(2026, 9, 1), date(2026, 9, 30))
    shifted_start = TimeWindow(date(2026, 9, 2), date(2026, 9, 30))
    shifted_end = TimeWindow(date(2026, 9, 1), date(2026, 10, 1))

    for other in (shifted_start, shifted_end):
        result = calculate_return_rate(
            jia_request(return_window=base, fulfillment_window=other)
        )
        assert result.window_mismatch is True
        assert result.return_rate is None
        assert result.return_rate_display is None
        assert "口径不一致" in "；".join(result.reasons)


def test_acc505_dates_are_preserved_as_given_in_reason():
    """提示中的窗口日期按业务日期原样展示，便于人工核对错位范围。"""
    result = calculate_return_rate(
        jia_request(
            return_window=TimeWindow(date(2026, 9, 1), date(2026, 9, 30)),
            fulfillment_window=TimeWindow(date(2026, 9, 15), date(2026, 10, 14)),
        )
    )
    reason = "；".join(result.reasons)
    assert "退货窗口 2026-09-01 至 2026-09-30" in reason
    assert "履约窗口 2026-09-15 至 2026-10-14" in reason
