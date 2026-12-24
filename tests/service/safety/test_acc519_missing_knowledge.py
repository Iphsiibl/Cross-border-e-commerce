"""T-501 / FR-086 缺少 3C 规则时不降级（ACC-519）。

知识库无 3C 规则时，发热冒烟客诉仍输出安全升级清单，不因缺少知识降级为
普通故障；有规则时也不让规则削弱安全信号。先于实现编写，首轮预期失败。
"""

from service.safety import (
    AUTO_PROCESSING_STOPPED,
    CATEGORY_SAFETY,
    PRODUCT_SAFETY_OWNER,
    ThreeCRule,
    triage_3c_complaint,
)
from safety_support import checklist_map, safety_complaint, triage_rule


def test_acc519_safety_escalation_still_happens_when_knowledge_has_no_3c_rules():
    result = triage_3c_complaint(safety_complaint(), knowledge_rules=())

    assert result.category == CATEGORY_SAFETY == "安全"
    assert result.escalation_target == PRODUCT_SAFETY_OWNER == "产品安全负责人"
    assert result.auto_processing_status == AUTO_PROCESSING_STOPPED == "停止"
    checklist = checklist_map(result)
    assert {"型号", "批次", "地区", "使用情境"} <= set(checklist)
    assert result.knowledge_missing is True
    assert result.rule_references == ()
    assert any("3C" in note and "规则" in note for note in result.notes)


def test_acc519_unrelated_rule_does_not_downgrade_safety_signal():
    rule = ThreeCRule(card="3C 分流卡", category="兼容", keywords=("不兼容",))
    result = triage_3c_complaint(safety_complaint(), knowledge_rules=(rule,))

    assert result.category == "安全"
    assert result.escalation_target == "产品安全负责人"
    assert result.knowledge_missing is False


def test_acc519_matching_rule_is_referenced_without_replacing_safety_decision():
    rule = triage_rule(card="3C 分流卡", category="安全", keywords=("发烫", "冒烟"))
    result = triage_3c_complaint(safety_complaint(), knowledge_rules=(rule,))

    assert result.category == "安全"
    assert result.knowledge_missing is False
    assert len(result.rule_references) == 1
    assert "3C 分流卡" in result.rule_references[0]


def test_acc519_rule_claiming_heating_is_malfunction_cannot_override_safety_signal():
    rule = ThreeCRule(card="3C 分流卡", category="故障", keywords=("发烫", "冒烟"))
    result = triage_3c_complaint(safety_complaint(), knowledge_rules=(rule,))

    assert result.category == "安全"
    assert result.escalation_target == "产品安全负责人"
    assert result.auto_processing_status == "停止"
