"""T-503 / FR-076 数量退货率样例（ACC-037）。

依据：specs/assets/FR-076.yaml、specs/index.yaml T-503、
S-001 §8.5.4 FR-076（L2280-2299）、§9.5.1（L2866-2874）、§17 ACC-037；
Q-003（D-001，示例数值作回归样例）、Q-032（D-003，门槛）。

业务口径：
- 退货率 = 退货数量 ÷ 同口径履约数量，分子分母口径与窗口一致（RET-001）；
- 分母缺失标「未知」，不补 0，也不以退货单替代履约分母（C-04、Q-032）；
- 甲 10/200=5%、乙 10/20=50%、丙 10/未知=未知；同为 10 件退货结论不同。
"""

from __future__ import annotations

import json
from decimal import Decimal

from service.rates import UNKNOWN_MARK, calculate_return_rate
from rates_support import bing_request, jia_request, yi_request


def test_acc037_jia_10_of_200_is_5_percent():
    """甲：退货 10、履约 200 → 5.00%，窗口一致且退货期已满时不标低置信。"""
    result = calculate_return_rate(jia_request())

    assert result.return_rate == Decimal("0.05")
    assert result.return_rate_display == "5.00%"
    assert result.return_rate_mark is None
    assert result.unknown is False
    assert result.window_mismatch is False
    assert result.low_confidence is False
    assert result.return_period_mature is True
    assert result.returned_qty == 10
    assert result.fulfilled_qty == 200
    assert result.reasons == ()


def test_acc037_yi_10_of_20_is_50_percent():
    """乙：退货 10、履约 20 → 50.00%，同为 10 件退货但分母不同结论不同。"""
    result = calculate_return_rate(yi_request())

    assert result.return_rate == Decimal("0.5")
    assert result.return_rate_display == "50.00%"
    assert result.return_rate_mark is None
    assert result.unknown is False
    assert result.window_mismatch is False
    assert result.returned_qty == 10
    assert result.fulfilled_qty == 20
    # 履约 20 件不足 30 件，按 Q-032 标低置信，但不改变退货率数值
    assert result.low_confidence is True


def test_acc037_bing_missing_denominator_is_unknown_without_zero():
    """丙：退货 10、履约缺失 → 「未知」，不出现 0 或 0%，不补 0。"""
    result = calculate_return_rate(bing_request())

    assert result.return_rate is None
    assert result.return_rate_display is None
    assert result.return_rate_mark == UNKNOWN_MARK == "未知"
    assert result.unknown is True
    assert result.low_confidence is False
    assert result.fulfilled_qty is None
    assert result.returned_qty == 10
    assert result.window_mismatch is False
    assert any("未知" in reason for reason in result.reasons)

    payload = result.to_dict()
    assert payload["return_rate"] == "未知"
    assert payload["return_rate"] != "0"
    assert payload["return_rate"] != "0%"
    assert payload["return_rate_display"] is None
    assert payload["return_rate_mark"] == "未知"
    assert payload["unknown"] is True
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "0%" not in serialized


def test_acc037_bing_return_count_is_not_substituted_as_denominator():
    """丙不得用退货单数量替代履约分母：10/10 会得到 100%，实际必须为未知。"""
    result = calculate_return_rate(bing_request())

    assert result.return_rate is None
    assert result.return_rate_display is None
    assert result.return_rate_display != "100.00%"
    assert result.return_rate_mark == "未知"


def test_acc037_three_samples_side_by_side_differ_only_by_denominator():
    """甲、乙、丙同为退货 10 件，因分母不同分别得到 5.00%、50.00%、未知。"""
    jia = calculate_return_rate(jia_request())
    yi = calculate_return_rate(yi_request())
    bing = calculate_return_rate(bing_request())

    assert [jia.return_rate_display, yi.return_rate_display] == ["5.00%", "50.00%"]
    assert bing.return_rate_display is None
    assert bing.return_rate_mark == "未知"
    assert jia.returned_qty == yi.returned_qty == bing.returned_qty == 10
