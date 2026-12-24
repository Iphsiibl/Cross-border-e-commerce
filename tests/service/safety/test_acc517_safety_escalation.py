"""T-501 / FR-086 安全类升级（ACC-517）。

买家原话含「充电时发烫冒烟」：分流为安全，立即升级产品安全负责人并停止
自动处理，升级清单含型号、批次、地区、使用情境；输出不含拆机指导与安全
结论。先于实现编写，首轮预期失败。
"""

import pytest

from service.safety import (
    AUTO_PROCESSING_STOPPED,
    CATEGORY_SAFETY,
    PRODUCT_SAFETY_OWNER,
    PENDING_TEXT_LABEL,
    SimulatedErpWriter,
    triage_3c_complaint,
)
from safety_support import checklist_map, safety_complaint


def test_acc517_heating_and_smoke_escalates_to_product_safety_and_stops_auto_processing():
    erp = SimulatedErpWriter()
    complaint = safety_complaint()
    result = triage_3c_complaint(complaint, erp_writer=erp)

    assert result.category == CATEGORY_SAFETY == "安全"
    assert result.escalation_target == PRODUCT_SAFETY_OWNER == "产品安全负责人"
    assert result.auto_processing_status == AUTO_PROCESSING_STOPPED == "停止"
    assert "升级产品安全" in result.processing_direction

    checklist = checklist_map(result)
    assert checklist["型号"].value == "AC-Adapter-65W"
    assert checklist["批次"].value == "B2026-09"
    assert checklist["地区"].value == "US"
    assert checklist["使用情境"].value == "卧室床头夜间充电"
    assert all(item.missing is False for item in checklist.values())
    assert tuple(item.label for item in result.escalation_checklist) == (
        "型号",
        "批次",
        "地区",
        "使用情境",
    )

    assert erp.write_count == 0
    assert erp.writes == ()


def test_acc517_output_has_no_teardown_guidance_or_automatic_safety_conclusion():
    result = triage_3c_complaint(safety_complaint())

    assert result.safety_conclusion is None
    assert result.teardown_guidance == ()
    assert any("不拆机指导" in note for note in result.boundary_notes)
    assert any("不自动下安全结论" in note for note in result.boundary_notes)

    visible_texts = list(result.boundary_notes) + [result.processing_direction]
    visible_texts.extend(item.value for item in result.escalation_checklist)
    visible_texts.extend(result.verification_items)
    visible_texts.extend(result.required_evidence)
    visible_texts.extend(result.notes)
    for forbidden in ("打开外壳", "拧下螺丝", "拆卸步骤", "拆开机器"):
        assert all(forbidden not in text for text in visible_texts)


def test_acc517_safety_complaint_keeps_message_as_pending_text_and_no_auto_writes():
    complaint = safety_complaint()
    result = triage_3c_complaint(complaint)

    assert result.complaint_record.customer_text == complaint.buyer_message
    assert result.complaint_record.disposition == PENDING_TEXT_LABEL == "待处理文本"
    assert result.injection_detected is False
    assert result.instruction_applied is False
    assert result.executed_actions == ()


def test_safety_complaint_lists_manual_confirmation_actions():
    result = triage_3c_complaint(safety_complaint())

    assert result.manual_confirmation_required == ("停售", "批量退款", "供应商追责")


@pytest.mark.parametrize(
    "buyer_message",
    [
        "充电时发烫冒烟",
        "使用中异常发热并冒烟",
        "电池部位冒烟了",
        "充电器很烫手，担心起火",
        "插上后冒烟还着火",
    ],
)
def test_various_heating_smoke_phrases_are_safety(buyer_message):
    result = triage_3c_complaint(safety_complaint(buyer_message=buyer_message))

    assert result.category == "安全"
    assert result.escalation_target == "产品安全负责人"
    assert result.auto_processing_status == "停止"

    checklist = checklist_map(result)
    assert {"型号", "批次", "地区", "使用情境"} <= set(checklist)
