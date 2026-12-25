"""T-503 / FR-076 低置信门槛与观察期边界（ACC-504）。

依据：FR-076 rules、Q-032（D-003）：履约不足 30 件或适用退货期未满则标
低置信；门槛按「不足 30 件」即 29 件低置信、30 件不因样本量低置信。
观察期边界：模块按调用方传入的观察截点（业务日期）判定，观察截点须覆盖履约
窗口结束日加适用退货期，即
`(observation_cutoff - fulfillment_window.end).days >= return_period_days`；
模块不含站点时区字段，不执行 Q-058「时区不明不得判成熟」，时区由调用方解析。
低样本时不得把短期波动判为质量问题（RET-002）。
"""

from __future__ import annotations

from datetime import date

from service.rates import (
    CONFIDENCE_NORMAL,
    LOW_CONFIDENCE,
    MIN_FULFILLED_QTY,
    UNKNOWN_MARK,
    calculate_return_rate,
)
from rates_support import (
    IMMATURE_CUTOFF,
    MATURE_CUTOFF,
    SEP_2026,
    jia_request,
)


def test_q189_excess_returns_keep_ratio_and_require_reconciliation():
    result = calculate_return_rate(jia_request(returned_qty=120, fulfilled_qty=100))
    assert result.return_rate_display == "120.00%"
    assert result.low_confidence and result.confidence == LOW_CONFIDENCE
    assert any("超过" in note and "人工复核" in note for note in result.notes)
    assert result.quality_judgment is None
    equal = calculate_return_rate(jia_request(returned_qty=100, fulfilled_qty=100))
    assert equal.return_rate_display == "100.00%"
    assert not equal.low_confidence


def test_acc504_fulfilled_29_is_low_confidence():
    """履约 29 件（不足 30）即使退货期已满，也输出 confidence=低置信。"""
    result = calculate_return_rate(
        jia_request(returned_qty=10, fulfilled_qty=29, observation_cutoff=MATURE_CUTOFF)
    )

    assert result.confidence == LOW_CONFIDENCE == "低置信"
    assert result.low_confidence is True
    assert result.return_period_mature is True
    assert result.return_rate is not None
    assert result.return_rate_display == "34.48%"
    joined = "；".join(result.notes)
    assert "29" in joined and "30" in joined
    assert "不得将短期波动判为质量问题" in joined
    assert result.quality_judgment is None


def test_acc504_fulfilled_30_and_return_period_mature_is_not_low_confidence():
    """履约 30 件且适用退货期已满 → 不标低置信。"""
    result = calculate_return_rate(
        jia_request(returned_qty=10, fulfilled_qty=30, observation_cutoff=MATURE_CUTOFF)
    )

    assert result.confidence == CONFIDENCE_NORMAL
    assert result.confidence != LOW_CONFIDENCE
    assert result.low_confidence is False
    assert result.return_period_mature is True
    assert result.return_rate is not None
    assert result.return_rate_display == "33.33%"
    assert result.quality_judgment is None
    assert all("不得将短期波动判为质量问题" not in note for note in result.notes)


def test_acc504_fulfilled_30_but_return_period_not_mature_is_low_confidence():
    """履约 30 件但观察截点未满适用退货期 → 标低置信。"""
    result = calculate_return_rate(
        jia_request(returned_qty=10, fulfilled_qty=30, observation_cutoff=IMMATURE_CUTOFF)
    )

    assert result.confidence == LOW_CONFIDENCE
    assert result.low_confidence is True
    assert result.return_period_mature is False
    assert result.return_rate is not None
    assert result.return_rate_display == "33.33%"
    joined = "；".join(result.notes)
    assert "适用退货期未满" in joined
    assert "不得将短期波动判为质量问题" in joined


def test_acc504_observation_period_boundary_exact_day_is_mature():
    """观察期边界：窗口结束日 2026-09-30 + 30 天 = 2026-10-30 当日即成熟；
    前一天 2026-10-29 尚未成熟。"""
    mature = calculate_return_rate(
        jia_request(returned_qty=10, fulfilled_qty=30, observation_cutoff=date(2026, 10, 30))
    )
    immature = calculate_return_rate(
        jia_request(returned_qty=10, fulfilled_qty=30, observation_cutoff=date(2026, 10, 29))
    )
    after = calculate_return_rate(
        jia_request(returned_qty=10, fulfilled_qty=30, observation_cutoff=date(2026, 10, 31))
    )

    assert mature.return_period_mature is True
    assert mature.low_confidence is False
    assert immature.return_period_mature is False
    assert immature.low_confidence is True
    assert after.return_period_mature is True
    assert after.low_confidence is False


def test_acc504_fulfilled_0_returns_unknown_not_zero_percent_or_infinity():
    """履约 0 件 → 返回「未知」，不输出 0% 或无穷大。"""
    for returned in (0, 10):
        result = calculate_return_rate(
            jia_request(returned_qty=returned, fulfilled_qty=0, observation_cutoff=MATURE_CUTOFF)
        )
        assert result.return_rate is None
        assert result.return_rate_display is None
        assert result.return_rate_mark == UNKNOWN_MARK == "未知"
        assert result.unknown is True
        assert result.confidence == "未知"
        assert result.low_confidence is False
        payload = result.to_dict()
        assert payload["return_rate"] == "未知"
        assert payload["return_rate_display"] is None
        assert payload["return_rate"] != "0%"
        assert "无穷" not in str(payload["return_rate"])


def test_acc504_threshold_constants():
    """试行门槛常量为 30 件，与 Q-032 一致。"""
    assert MIN_FULFILLED_QTY == 30
    assert SEP_2026.start == date(2026, 9, 1)
