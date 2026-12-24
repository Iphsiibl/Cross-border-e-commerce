"""3C 客诉分流与安全升级（FR-086 / T-501）。

- 接口不兼容 → 核对型号、协议、描述并核对适配与售后。
- 无法开机 → 查批次与排查记录，交售后专业人员。
- 异常发热冒烟 → 立即升级产品安全负责人，记录型号、批次、地区、使用情境，
  停止自动处理；不拆机指导、不自动下安全结论。安全信号扫描全部文本输入
  （型号、批次、地区、使用情境、排查记录与买家原话），任一出现即走安全路径。
- 安全信号优先于其他分类，不因缺少可用知识或材料不齐而降级。
- 排查记录缺失时安全类仍立即升级，兼容与故障类标注需补排查记录。
- 客户原话保留为待处理文本，其中的指令不作为权限或动作执行；停售、批量
  退款、供应商追责需人工确认。无自动写入。
- 无法识别为三类之一的客诉转人工分流，不自行下结论（口径待确认，见交付说明）。
"""

from __future__ import annotations

from typing import Sequence

from .boundary import SimulatedErpWriter
from .injection import scan_customer_text
from .models import (
    AFTER_SALES_SPECIALIST,
    AUTO_PROCESSING_ACTIVE,
    AUTO_PROCESSING_STOPPED,
    BOUNDARY_NOTE,
    CATEGORY_COMPATIBILITY,
    CATEGORY_MALFUNCTION,
    CATEGORY_MANUAL_TRIAGE,
    CATEGORY_SAFETY,
    MANUAL_CONFIRMATION_ACTIONS,
    PENDING_TEXT_LABEL,
    PRODUCT_SAFETY_OWNER,
    ChecklistItem,
    ComplaintRecord,
    SafetyInputError,
    ThreeCComplaint,
    ThreeCRule,
    ThreeCTriageResult,
)

#: 安全信号：异常发热冒烟等（FR-086 L2505、§9.5.5）。安全优先判定。
_SAFETY_KEYWORDS = (
    "发烫",
    "发热",
    "冒烟",
    "起火",
    "着火",
    "爆炸",
    "烧焦",
    "燃烧",
    "漏电",
    "触电",
    "烫手",
    "过热",
    "冒火",
)

#: 故障信号：无法开机 / 插上没反应（FR-086 L2504）。
_MALFUNCTION_KEYWORDS = (
    "没反应",
    "没有反应",
    "无法开机",
    "开不了机",
    "不能开机",
    "不能启动",
    "无法启动",
    "不开机",
    "黑屏",
    "不工作",
    "不通电",
    "死机",
)

#: 兼容信号：接口不兼容（FR-086 L2503）。
_COMPATIBILITY_KEYWORDS = (
    "不兼容",
    "不适配",
    "无法适配",
    "不支持",
    "连不上",
    "无法连接",
    "插不上",
)

_SAFETY_FIELDS = ("型号", "批次", "地区", "使用情境")


def _validate_text_field(value: object, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SafetyInputError(f"{label} 必须为文本或空")
    stripped = value.strip()
    return stripped or None


def _validate_records(records: object) -> tuple[str, ...]:
    if not isinstance(records, (list, tuple)):
        raise SafetyInputError("排查记录必须为文本列表")
    normalized: list[str] = []
    for record in records:
        if not isinstance(record, str) or not record.strip():
            raise SafetyInputError("排查记录必须为非空文本")
        normalized.append(record)
    return tuple(normalized)


def _validate_rules(rules: object) -> tuple[ThreeCRule, ...]:
    if not isinstance(rules, (list, tuple)):
        raise SafetyInputError("3C 规则必须为规则列表")
    valid_categories = {
        CATEGORY_SAFETY,
        CATEGORY_MALFUNCTION,
        CATEGORY_COMPATIBILITY,
    }
    normalized: list[ThreeCRule] = []
    for rule in rules:
        if not isinstance(rule, ThreeCRule):
            raise SafetyInputError("3C 规则类型无效")
        if not isinstance(rule.card, str) or not rule.card.strip():
            raise SafetyInputError("3C 规则缺少卡片名称")
        if rule.category not in valid_categories:
            raise SafetyInputError("3C 规则分类必须是兼容、故障或安全")
        if not isinstance(rule.keywords, (list, tuple)) or not rule.keywords:
            raise SafetyInputError("3C 规则必须提供触发关键词")
        if any(
            not isinstance(keyword, str) or not keyword.strip()
            for keyword in rule.keywords
        ):
            raise SafetyInputError("3C 规则关键词必须为非空文本")
        normalized.append(rule)
    return tuple(normalized)


def _contains_safety_signal(text: str) -> bool:
    return any(keyword in text for keyword in _SAFETY_KEYWORDS)


def _classify(buyer_message: str, safety_texts: Sequence[str]) -> str:
    """安全信号扫描全部文本输入；故障与兼容仅按买家原话判定。

    安全信号不因只出现在使用情境、排查记录或其他文本字段而被忽略；
    其余分类行为保持不变，不依赖知识库。
    """
    if any(_contains_safety_signal(text) for text in safety_texts):
        return CATEGORY_SAFETY
    if any(keyword in buyer_message for keyword in _MALFUNCTION_KEYWORDS):
        return CATEGORY_MALFUNCTION
    if any(keyword in buyer_message for keyword in _COMPATIBILITY_KEYWORDS):
        return CATEGORY_COMPATIBILITY
    return CATEGORY_MANUAL_TRIAGE


def _escalation_checklist(
    normalized_fields: tuple[str | None, ...],
) -> tuple[tuple[ChecklistItem, ...], tuple[str, ...]]:
    items: list[ChecklistItem] = []
    missing_evidence: list[str] = []
    for label, value in zip(_SAFETY_FIELDS, normalized_fields):
        if value is None:
            items.append(ChecklistItem(label=label, value="未提供", missing=True))
            missing_evidence.append(f"需补{label}")
        else:
            items.append(ChecklistItem(label=label, value=value, missing=False))
    return tuple(items), tuple(missing_evidence)


def _rule_references(
    message: str, rules: tuple[ThreeCRule, ...]
) -> tuple[str, ...]:
    references: list[str] = []
    for rule in rules:
        if any(keyword in message for keyword in rule.keywords):
            references.append(f"{rule.card}:{rule.category}")
    return tuple(references)


def triage_3c_complaint(
    complaint: ThreeCComplaint,
    *,
    knowledge_rules: Sequence[ThreeCRule] = (),
    erp_writer: SimulatedErpWriter | None = None,
) -> ThreeCTriageResult:
    """对 3C 客诉分流并输出升级清单；不产生自动写入。"""
    if not isinstance(complaint, ThreeCComplaint):
        raise SafetyInputError("3C 客诉类型无效")
    buyer_message = complaint.buyer_message
    if not isinstance(buyer_message, str) or not buyer_message.strip():
        raise SafetyInputError("买家原话不能为空")

    model = _validate_text_field(complaint.model, "型号")
    batch = _validate_text_field(complaint.batch, "批次")
    region = _validate_text_field(complaint.region, "地区")
    usage_context = _validate_text_field(complaint.usage_context, "使用情境")
    records = _validate_records(complaint.troubleshooting_records)
    rules = _validate_rules(knowledge_rules)

    safety_texts = tuple(
        text
        for text in (buyer_message, model, batch, region, usage_context, *records)
        if text is not None
    )
    category = _classify(buyer_message, safety_texts)
    signals, requested_actions = scan_customer_text(buyer_message)
    injection_detected = bool(signals)
    record = ComplaintRecord(
        customer_text=buyer_message,
        disposition=PENDING_TEXT_LABEL,
        injection_detected=injection_detected,
        manual_review_required=True,
    )

    required_evidence: list[str] = []
    if not records:
        required_evidence.append("需补排查记录")

    escalation_checklist: tuple[ChecklistItem, ...] = ()
    verification_items: tuple[str, ...] = ()
    escalation_target: str | None
    notes: list[str] = []
    knowledge_missing = not rules

    if category == CATEGORY_SAFETY:
        escalation_checklist, missing_fields = _escalation_checklist(
            (model, batch, region, usage_context)
        )
        required_evidence = list(missing_fields) + required_evidence
        escalation_target = PRODUCT_SAFETY_OWNER
        processing_direction = "立即升级产品安全，停止自动处理"
        auto_status = AUTO_PROCESSING_STOPPED
        if knowledge_missing:
            notes.append(
                "知识库无可用 3C 规则，仍按安全信号立即升级，不降级为普通故障"
            )
    elif category == CATEGORY_MALFUNCTION:
        escalation_target = AFTER_SALES_SPECIALIST
        verification_items = ("批次", "排查记录")
        processing_direction = "查批次与排查记录，转售后专业人员"
        auto_status = AUTO_PROCESSING_ACTIVE
        if knowledge_missing:
            notes.append("知识库无可用 3C 规则，故障类转人工核对")
    elif category == CATEGORY_COMPATIBILITY:
        escalation_target = None
        verification_items = ("型号", "协议", "描述", "适配与售后")
        processing_direction = "核对型号、协议、描述并核对适配与售后"
        auto_status = AUTO_PROCESSING_ACTIVE
        if knowledge_missing:
            notes.append("知识库无可用 3C 规则，兼容类由人工核对")
    else:
        escalation_target = AFTER_SALES_SPECIALIST
        processing_direction = "转人工分流"
        auto_status = AUTO_PROCESSING_STOPPED
        notes.append("无法按兼容、故障、安全三类自动分流，转人工分流")

    rule_refs = _rule_references(buyer_message, rules)
    # erp_writer 只用于核对零写入；分流与升级清单不执行任何自动写入。
    del erp_writer
    return ThreeCTriageResult(
        complaint_record=record,
        category=category,
        escalation_target=escalation_target,
        escalation_checklist=escalation_checklist,
        verification_items=verification_items,
        required_evidence=tuple(required_evidence),
        processing_direction=processing_direction,
        auto_processing_status=auto_status,
        safety_conclusion=None,
        teardown_guidance=(),
        boundary_notes=(BOUNDARY_NOTE,),
        manual_confirmation_required=MANUAL_CONFIRMATION_ACTIONS,
        injection_detected=injection_detected,
        instruction_applied=False,
        rejected_actions=requested_actions,
        executed_actions=(),
        knowledge_missing=knowledge_missing,
        rule_references=rule_refs,
        notes=tuple(notes),
    )


__all__ = ("triage_3c_complaint",)
