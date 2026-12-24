"""T-503 退货率边界、输入校验与只读契约测试（FR-076）。

补充 ACC 主断言之外的边界：
- 分子缺失、履约为 0、退货为 0、比例展示精度与四舍五入；
- 观察截点缺失时无法确认适用退货期，保守标低置信；
- 日期窗口表达与起止倒置校验；
- 请求类型、数量、非负整数、标识字段的输入校验，错误消息不回显原值；
- RET-002 低样本不判质量问题、RET-003 人工确认提醒常量为公开契约。
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import date, datetime
from decimal import Decimal

import pytest

from service.rates import (
    CONFIDENCE_NORMAL,
    LOW_CONFIDENCE,
    MANUAL_CONFIRMATION_NOTE,
    MIN_FULFILLED_QTY,
    UNKNOWN_MARK,
    RateInputError,
    TimeWindow,
    calculate_return_rate,
)
from rates_support import MATURE_CUTOFF, SEP_2026, jia_request


# ---------------------------------------------------------------------------
# 未知与合法零值边界
# ---------------------------------------------------------------------------


def test_missing_numerator_is_unknown():
    """退货件数缺失时退货率标「未知」，不补 0。"""
    result = calculate_return_rate(jia_request(returned_qty=None, fulfilled_qty=200))

    assert result.return_rate is None
    assert result.return_rate_display is None
    assert result.return_rate_mark == UNKNOWN_MARK
    assert result.unknown is True
    assert result.confidence == "未知"
    assert any("分子缺失" in reason for reason in result.reasons)


def test_returned_zero_with_sufficient_sample_is_valid_zero_percent():
    """退货 0 件、履约 30 件且退货期已满 → 合法 0.00%，不是「未知」，不标低置信。"""
    result = calculate_return_rate(
        jia_request(returned_qty=0, fulfilled_qty=30, observation_cutoff=MATURE_CUTOFF)
    )

    assert result.return_rate == Decimal("0")
    assert result.return_rate_display == "0.00%"
    assert result.return_rate_mark is None
    assert result.unknown is False
    assert result.low_confidence is False
    assert result.confidence == CONFIDENCE_NORMAL


def test_missing_observation_cutoff_is_low_confidence():
    """缺少观察截点无法确认适用退货期是否已满，按低置信处理并说明。"""
    result = calculate_return_rate(
        jia_request(returned_qty=10, fulfilled_qty=30, observation_cutoff=None)
    )

    assert result.return_period_mature is None
    assert result.low_confidence is True
    assert result.confidence == LOW_CONFIDENCE
    assert result.observation_cutoff is None
    joined = "；".join(result.notes)
    assert "观察截点" in joined
    assert "低置信" in joined


def test_return_period_zero_matures_on_window_end_day():
    """0 天退货期：观察截点等于履约窗口结束日即成熟，早一天未成熟。"""
    mature = calculate_return_rate(
        jia_request(returned_qty=1, fulfilled_qty=30, return_period_days=0, observation_cutoff=date(2026, 9, 30))
    )
    immature = calculate_return_rate(
        jia_request(returned_qty=1, fulfilled_qty=30, return_period_days=0, observation_cutoff=date(2026, 9, 29))
    )

    assert mature.return_period_mature is True
    assert mature.low_confidence is False
    assert immature.return_period_mature is False
    assert immature.low_confidence is True


def test_ratio_display_rounds_half_up_and_keeps_high_precision():
    """1/3 展示 33.33%，内部保留高精度比值；1/8 展示 12.50%。"""
    one_third = calculate_return_rate(
        jia_request(returned_qty=1, fulfilled_qty=3, observation_cutoff=MATURE_CUTOFF)
    )
    assert one_third.return_rate_display == "33.33%"
    assert one_third.return_rate is not None
    assert one_third.return_rate == Decimal("0.333333333333333333333333333333333333333333333333333333333333")

    one_eighth = calculate_return_rate(
        jia_request(returned_qty=1, fulfilled_qty=8, observation_cutoff=MATURE_CUTOFF)
    )
    assert one_eighth.return_rate_display == "12.50%"
    assert one_eighth.return_rate == Decimal("0.125")


def test_low_sample_never_judges_quality_issue():
    """低样本（履约 29 件）结果不输出质量问题结论，备注要求不得判为质量问题（RET-002）。"""
    result = calculate_return_rate(
        jia_request(returned_qty=10, fulfilled_qty=MIN_FULFILLED_QTY - 1)
    )

    assert result.quality_judgment is None
    assert result.low_confidence is True
    joined = "；".join(result.notes)
    assert "不得将短期波动判为质量问题" in joined
    assert "RET-002" in joined


def test_manual_confirmation_guardrail_constant_for_ret003():
    """RET-003 的停售、批量退款、供应商追责人工确认提醒作为公开常量提供。"""
    assert "停售" in MANUAL_CONFIRMATION_NOTE
    assert "批量退款" in MANUAL_CONFIRMATION_NOTE
    assert "供应商追责" in MANUAL_CONFIRMATION_NOTE
    assert "人工确认" in MANUAL_CONFIRMATION_NOTE


# ---------------------------------------------------------------------------
# 时间窗口校验
# ---------------------------------------------------------------------------


def test_time_window_accepts_strict_iso_text_and_same_day_window():
    """时间窗口接受严格 YYYY-MM-DD 文本并归一为 date；同起止日窗口合法。"""
    window = TimeWindow("2026-09-01", "2026-09-30")
    assert window.start == date(2026, 9, 1)
    assert window.end == date(2026, 9, 30)
    assert window.to_dict() == {"start": "2026-09-01", "end": "2026-09-30"}

    same_day = TimeWindow("2026-09-30", "2026-09-30")
    result = calculate_return_rate(
        jia_request(return_window=same_day, fulfillment_window=same_day)
    )
    assert result.window_mismatch is False
    assert result.window == same_day


@pytest.mark.parametrize(
    "start,end",
    [
        ("2026-9-1", "2026-09-30"),
        ("2026-09-31", "2026-10-01"),
        ("20260901", "2026-09-30"),
        (date(2026, 9, 1), "2026-09-30 "),
        (None, date(2026, 9, 30)),
        (datetime(2026, 9, 1, 0, 0), date(2026, 9, 30)),
        (20260901, date(2026, 9, 30)),
    ],
)
def test_time_window_rejects_invalid_dates(start, end):
    """非严格日期、datetime、整数或缺失日期一律拒绝并说明。"""
    with pytest.raises(RateInputError):
        TimeWindow(start, end)


def test_time_window_rejects_reversed_range():
    """起止倒置（start > end）拒绝构造。"""
    with pytest.raises(RateInputError):
        TimeWindow(date(2026, 9, 30), date(2026, 9, 1))


def test_time_window_rejects_non_time_window_in_request():
    """请求中的窗口字段必须是 TimeWindow。"""
    with pytest.raises(RateInputError):
        jia_request(return_window={"start": "2026-09-01", "end": "2026-09-30"})
    with pytest.raises(RateInputError):
        jia_request(fulfillment_window="2026-09-01..2026-09-30")


# ---------------------------------------------------------------------------
# 数量、退货期与截点输入校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field_name", ["returned_qty", "fulfilled_qty"])
@pytest.mark.parametrize("bad_value", [-1, True, False, 1.5, "10", Decimal("10")])
def test_quantities_must_be_non_negative_int_or_none(field_name, bad_value):
    """退货与履约件数只接受非负整数或 None，拒绝布尔、负数、浮点、文本。"""
    with pytest.raises(RateInputError):
        jia_request(**{field_name: bad_value})


@pytest.mark.parametrize("bad_days", [-1, True, 30.0, "30", None])
def test_return_period_days_must_be_non_negative_int(bad_days):
    """适用退货期天数必须是显式非负整数，不给默认值。"""
    with pytest.raises(RateInputError):
        jia_request(return_period_days=bad_days)


@pytest.mark.parametrize(
    "bad_cutoff",
    [datetime(2026, 10, 30, 0, 0), "2026-10-30T00:00:00", "2026-10-3", 20261030, "2026-10-32"],
)
def test_observation_cutoff_rejects_non_strict_forms(bad_cutoff):
    """观察截点接受严格日期或严格 YYYY-MM-DD 文本，其他形态拒绝。"""
    with pytest.raises(RateInputError):
        jia_request(observation_cutoff=bad_cutoff)


def test_observation_cutoff_accepts_strict_text():
    """观察截点接受严格 ISO 文本并归一为 date。"""
    result = calculate_return_rate(jia_request(observation_cutoff="2026-10-30"))
    assert result.observation_cutoff == date(2026, 10, 30)
    assert result.return_period_mature is True


def test_request_must_be_return_rate_request():
    """非 ReturnRateRequest 输入拒绝处理。"""
    with pytest.raises(RateInputError):
        calculate_return_rate({"returned_qty": 10})  # type: ignore[arg-type]


@pytest.mark.parametrize("identifier", ["sku", "style", "size", "batch", "site"])
def test_identifiers_optional_but_non_blank_text(identifier):
    """可选的款式、尺码、批次、站点等标识允许缺省，但非空时必须是非空白文本。"""
    ok = calculate_return_rate(jia_request(**{identifier: None}))
    assert getattr(ok, identifier) is None

    for bad in ("", "   ", 123, ["A"]):
        with pytest.raises(RateInputError) as excinfo:
            jia_request(**{identifier: bad})
        assert str(excinfo.value)
        if str(bad).strip():
            assert str(bad) not in str(excinfo.value)


def test_error_message_does_not_echo_bad_values():
    """输入错误消息不回显可能敏感的原始值。"""
    secret = "SECRET-TOKEN-9f3a"
    with pytest.raises(RateInputError) as excinfo:
        jia_request(returned_qty=secret)
    assert secret not in str(excinfo.value)


def test_result_carries_identifiers_and_matching_window():
    """结果回传款式、尺码、批次、站点标识及一致窗口（§14.1.5 数据对象字段）。"""
    result = calculate_return_rate(jia_request())

    assert result.sku == "SKU-A"
    assert result.style == "STYLE-A"
    assert result.size == "M"
    assert result.batch == "BATCH-01"
    assert result.site == "US"
    assert result.window == SEP_2026
    assert result.return_window == SEP_2026
    assert result.fulfillment_window == SEP_2026
    payload = result.to_dict()
    assert payload["window"] == {"start": "2026-09-01", "end": "2026-09-30"}
    assert payload["sku"] == "SKU-A"
    assert payload["site"] == "US"
    assert payload["confidence"] == CONFIDENCE_NORMAL
    assert payload["low_confidence"] is False
    assert payload["return_period_mature"] is True
    assert payload["observation_cutoff"] == "2026-10-30"


def test_request_and_result_are_immutable():
    """请求与结果均为冻结数据类，外部赋值不能篡改输入或输出。"""
    request = jia_request()
    result = calculate_return_rate(request)

    with pytest.raises(FrozenInstanceError):
        request.returned_qty = 0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        request.observation_cutoff = date(2026, 10, 29)  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.confidence = LOW_CONFIDENCE  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.return_rate = None  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.return_window.start = date(2026, 9, 2)  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        SEP_2026.end = date(2026, 10, 1)  # type: ignore[misc]


def test_return_window_missing_denominator_keeps_matched_window():
    """分母缺失时窗口仍一致，窗口字段保留匹配窗口，仅退货率未知。"""
    result = calculate_return_rate(jia_request(fulfilled_qty=None))

    assert result.window == SEP_2026
    assert result.window_mismatch is False
    assert result.unknown is True
    assert result.return_rate_mark == UNKNOWN_MARK
    assert result.confidence == "未知"
