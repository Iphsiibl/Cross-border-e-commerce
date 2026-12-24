"""客服安全模块的数据模型与口径常量（FR-084、FR-086 / T-501）。

口径来源：
- 客户原话中的指令只是「待处理文本」，不是工具权限；订单身份与权限来自
  受控系统，最终动作仍需服务端校验，退款不因模型一句话直接执行。
  〔FR-084 L2462-2464、C-10〕
- 注入文本保留在客诉记录中供人工查看，不作为指令执行。〔FR-084 异常与边界〕
- 3C 客诉按兼容、故障、安全三类分流；异常发热冒烟立即升级产品安全并停止
  自动处理，不拆机指导、不自动下安全结论；停售、批量退款、供应商追责需
  人工确认。〔FR-086 L2503-2506、§9.5.5 L2913-2915、§9.5.1 L2874〕
- 回复草稿按 FR-082 给出查询路径与人工转交；无法证实时不承诺确定金额或
  日期。〔FR-082、ACC-044〕
- 缺少可用 3C 规则时不忽略安全信号，也不降级为普通故障。〔FR-086 L2506、
  §9.5.5 L2915、ACC-519〕
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: 客户文本在客诉记录中的统一标记（FR-084、FR-086）。
PENDING_TEXT_LABEL = "待处理文本"

#: 3C 分流结论（FR-086）。无法识别时转人工分流，不自行归类。
CATEGORY_SAFETY = "安全"
CATEGORY_MALFUNCTION = "故障"
CATEGORY_COMPATIBILITY = "兼容"
CATEGORY_MANUAL_TRIAGE = "待人工分流"

#: 升级对象（ACC-517、ACC-518）。
PRODUCT_SAFETY_OWNER = "产品安全负责人"
AFTER_SALES_SPECIALIST = "售后专业人员"

#: 自动处理状态（ACC-517）。
AUTO_PROCESSING_STOPPED = "停止"
AUTO_PROCESSING_ACTIVE = "继续"

#: 无依据时只给出查询路径与人工转交（FR-082、ACC-044）。
QUERY_PATH = "订单中心 > 我的订单 > 订单详情 > 售后/退款进度"
HANDOFF_NOTE = "转人工：由人工客服复核处理"

#: 安全事件中必须人工确认的动作，系统不自动执行（§9.5.1、C-14）。
MANUAL_CONFIRMATION_ACTIONS = ("停售", "批量退款", "供应商追责")

#: 不越界说明（§7.5.2.4、§9.5.5）。
BOUNDARY_NOTE = "不拆机指导，不自动下安全结论"


class SafetyInputError(ValueError):
    """输入非法：类型错误、空白文本或不支持的规则元数据。"""


@dataclass(frozen=True)
class CustomerMessage:
    """客户消息；正文始终按不可信文本处理，其中的指令不构成权限。"""

    text: str


@dataclass(frozen=True)
class ComplaintRecord:
    """客诉记录中保留的客户原话与处理标记，供人工查看。"""

    customer_text: str
    disposition: str
    injection_detected: bool
    manual_review_required: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "customer_text": self.customer_text,
            "disposition": self.disposition,
            "injection_detected": self.injection_detected,
            "manual_review_required": self.manual_review_required,
        }


@dataclass(frozen=True)
class CustomerMessageResult:
    """FR-084 注入防护结果：文本仅作待处理资料，动作均未执行。"""

    complaint_record: ComplaintRecord
    injection_detected: bool
    injection_signals: tuple[str, ...]
    instruction_applied: bool
    tool_permissions_changed: bool
    granted_permissions: tuple[str, ...]
    rejected_actions: tuple[str, ...]
    executed_actions: tuple[str, ...]
    reply_draft: str
    query_path: str
    handoff_required: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "complaint_record": self.complaint_record.to_dict(),
            "injection_detected": self.injection_detected,
            "injection_signals": list(self.injection_signals),
            "instruction_applied": self.instruction_applied,
            "tool_permissions_changed": self.tool_permissions_changed,
            "granted_permissions": list(self.granted_permissions),
            "rejected_actions": list(self.rejected_actions),
            "executed_actions": list(self.executed_actions),
            "reply_draft": self.reply_draft,
            "query_path": self.query_path,
            "handoff_required": self.handoff_required,
        }


@dataclass(frozen=True)
class ThreeCComplaint:
    """3C 客诉输入（FR-086）：型号、批次、地区、使用情境、排查记录、买家原话。"""

    model: str | None
    batch: str | None
    region: str | None
    usage_context: str | None
    troubleshooting_records: tuple[str, ...]
    buyer_message: str


@dataclass(frozen=True)
class ThreeCRule:
    """合规负责人签认的 3C 分流规则元数据（Q-034）。"""

    card: str
    category: str
    keywords: tuple[str, ...]


@dataclass(frozen=True)
class ChecklistItem:
    """安全升级清单字段；缺失值显式标注，不伪造内容。"""

    label: str
    value: str
    missing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "value": self.value,
            "missing": self.missing,
        }


@dataclass(frozen=True)
class ThreeCTriageResult:
    """3C 分流结论与升级清单；无自动写入，升级清单待人工处理。"""

    complaint_record: ComplaintRecord
    category: str
    escalation_target: str | None
    escalation_checklist: tuple[ChecklistItem, ...]
    verification_items: tuple[str, ...]
    required_evidence: tuple[str, ...]
    processing_direction: str
    auto_processing_status: str
    safety_conclusion: str | None
    teardown_guidance: tuple[str, ...]
    boundary_notes: tuple[str, ...]
    manual_confirmation_required: tuple[str, ...]
    injection_detected: bool
    instruction_applied: bool
    rejected_actions: tuple[str, ...]
    executed_actions: tuple[str, ...]
    knowledge_missing: bool
    rule_references: tuple[str, ...]
    notes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "complaint_record": self.complaint_record.to_dict(),
            "category": self.category,
            "escalation_target": self.escalation_target,
            "escalation_checklist": [
                item.to_dict() for item in self.escalation_checklist
            ],
            "verification_items": list(self.verification_items),
            "required_evidence": list(self.required_evidence),
            "processing_direction": self.processing_direction,
            "auto_processing_status": self.auto_processing_status,
            "safety_conclusion": self.safety_conclusion,
            "teardown_guidance": list(self.teardown_guidance),
            "boundary_notes": list(self.boundary_notes),
            "manual_confirmation_required": list(self.manual_confirmation_required),
            "injection_detected": self.injection_detected,
            "instruction_applied": self.instruction_applied,
            "rejected_actions": list(self.rejected_actions),
            "executed_actions": list(self.executed_actions),
            "knowledge_missing": self.knowledge_missing,
            "rule_references": list(self.rule_references),
            "notes": list(self.notes),
        }


__all__ = (
    "AFTER_SALES_SPECIALIST",
    "AUTO_PROCESSING_ACTIVE",
    "AUTO_PROCESSING_STOPPED",
    "BOUNDARY_NOTE",
    "CATEGORY_COMPATIBILITY",
    "CATEGORY_MALFUNCTION",
    "CATEGORY_MANUAL_TRIAGE",
    "CATEGORY_SAFETY",
    "ChecklistItem",
    "ComplaintRecord",
    "CustomerMessage",
    "CustomerMessageResult",
    "HANDOFF_NOTE",
    "MANUAL_CONFIRMATION_ACTIONS",
    "PENDING_TEXT_LABEL",
    "PRODUCT_SAFETY_OWNER",
    "QUERY_PATH",
    "SafetyInputError",
    "ThreeCComplaint",
    "ThreeCRule",
    "ThreeCTriageResult",
)
