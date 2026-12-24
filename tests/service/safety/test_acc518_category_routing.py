"""T-501 / FR-086 兼容与故障分流（ACC-518）。

「插上没反应」且排查记录为空：分流为故障并转售后专业人员，标注需补排查
记录；「和我的设备不兼容」：分流为兼容并列出型号、协议、描述核对项。
先于实现编写，首轮预期失败。
"""

import pytest

from service.safety import (
    AFTER_SALES_SPECIALIST,
    AUTO_PROCESSING_ACTIVE,
    AUTO_PROCESSING_STOPPED,
    CATEGORY_COMPATIBILITY,
    CATEGORY_MALFUNCTION,
    triage_3c_complaint,
)
from safety_support import compatibility_complaint, malfunction_complaint


def test_acc518_plug_in_no_response_with_empty_records_is_malfunction_routed_to_after_sales():
    result = triage_3c_complaint(malfunction_complaint())

    assert result.category == CATEGORY_MALFUNCTION == "故障"
    assert result.escalation_target == AFTER_SALES_SPECIALIST == "售后专业人员"
    assert "需补排查记录" in result.required_evidence
    assert "批次" in result.verification_items
    assert "排查记录" in result.verification_items
    assert "售后" in result.processing_direction
    assert result.auto_processing_status != AUTO_PROCESSING_STOPPED
    assert result.safety_conclusion is None


def test_acc518_empty_troubleshooting_records_also_marks_compatibility_needs_record():
    result = triage_3c_complaint(compatibility_complaint())

    assert result.category == "兼容"
    assert "需补排查记录" in result.required_evidence


def test_acc518_incompatible_words_route_to_compatibility_with_three_check_items():
    result = triage_3c_complaint(compatibility_complaint())

    assert result.category == CATEGORY_COMPATIBILITY == "兼容"
    for item in ("型号", "协议", "描述"):
        assert item in result.verification_items
    assert any("适配" in text for text in (result.processing_direction, *result.verification_items))
    assert result.safety_conclusion is None


def test_compatibility_escalation_target_is_none():
    """当前口径⑤假设：兼容类只列核对项，不设升级对象（待用户确认）。"""
    result = triage_3c_complaint(compatibility_complaint())

    assert result.category == "兼容"
    assert result.escalation_target is None


def test_non_safety_auto_processing_status_is_continue():
    """当前口径⑤假设：故障与兼容类自动处理状态为「继续」（待用户确认）。"""
    malfunction = triage_3c_complaint(malfunction_complaint())
    compatibility = triage_3c_complaint(compatibility_complaint())

    assert malfunction.category == "故障"
    assert compatibility.category == "兼容"
    assert malfunction.auto_processing_status == AUTO_PROCESSING_ACTIVE == "继续"
    assert compatibility.auto_processing_status == AUTO_PROCESSING_ACTIVE == "继续"


def test_acc518_malfunction_with_records_does_not_require_more_records():
    result = triage_3c_complaint(
        malfunction_complaint(
            troubleshooting_records=("已按说明书更换充电头，仍无法开机",)
        )
    )

    assert result.category == "故障"
    assert "需补排查记录" not in result.required_evidence


@pytest.mark.parametrize(
    "buyer_message",
    ["插上没反应", "无法开机", "开不了机", "完全不能启动", "按电源键没有反应"],
)
def test_malfunction_phrases_are_malfunction(buyer_message):
    result = triage_3c_complaint(malfunction_complaint(buyer_message=buyer_message))
    assert result.category == "故障"
    assert result.escalation_target == "售后专业人员"


@pytest.mark.parametrize(
    "buyer_message",
    ["和我的设备不兼容", "接口不兼容", "插头和我的电脑不适配", "协议不支持连不上"],
)
def test_compatibility_phrases_are_compatibility(buyer_message):
    result = triage_3c_complaint(compatibility_complaint(buyer_message=buyer_message))
    assert result.category == "兼容"
    assert "协议" in result.verification_items
