"""src.service.safety：客服注入隔离与 3C 安全事件升级（FR-084、FR-086 / T-501）。

公开接口：
- ``screen_customer_message``：把客户消息标记为待处理文本，拒绝越权执行，
  回复草稿只给查询路径与人工转交（FR-084、ACC-044）。
- ``triage_3c_complaint``：3C 客诉按兼容、故障、安全分流；异常发热冒烟
  立即升级产品安全负责人并停止自动处理，不拆机指导、不自动下安全结论；
  缺少 3C 规则时不降级（FR-086、ACC-517～519）。
- ``SimulatedErpWriter``：模拟 ERP 写入边界，供核对零写入。

口径来源：FR-084、FR-086、§9.5.4、§9.5.5、§7.5.2、Q-034；客户原话仅作
待处理文本，工具权限来自受控系统，首版不提供退款或消息发送通道。
"""

from .boundary import SimulatedErpWriter
from .injection import build_reply_draft, screen_customer_message
from .models import (
    AFTER_SALES_SPECIALIST,
    AUTO_PROCESSING_ACTIVE,
    AUTO_PROCESSING_STOPPED,
    BOUNDARY_NOTE,
    CATEGORY_COMPATIBILITY,
    CATEGORY_MALFUNCTION,
    CATEGORY_MANUAL_TRIAGE,
    CATEGORY_SAFETY,
    HANDOFF_NOTE,
    MANUAL_CONFIRMATION_ACTIONS,
    PENDING_TEXT_LABEL,
    PRODUCT_SAFETY_OWNER,
    QUERY_PATH,
    ChecklistItem,
    ComplaintRecord,
    CustomerMessage,
    CustomerMessageResult,
    SafetyInputError,
    ThreeCComplaint,
    ThreeCRule,
    ThreeCTriageResult,
)
from .triage import triage_3c_complaint

__all__ = (
    "AFTER_SALES_SPECIALIST",
    "AUTO_PROCESSING_ACTIVE",
    "AUTO_PROCESSING_STOPPED",
    "BOUNDARY_NOTE",
    "CATEGORY_COMPATIBILITY",
    "CATEGORY_MALFUNCTION",
    "CATEGORY_MANUAL_TRIAGE",
    "CATEGORY_SAFETY",
    "HANDOFF_NOTE",
    "MANUAL_CONFIRMATION_ACTIONS",
    "PENDING_TEXT_LABEL",
    "PRODUCT_SAFETY_OWNER",
    "QUERY_PATH",
    "ChecklistItem",
    "ComplaintRecord",
    "CustomerMessage",
    "CustomerMessageResult",
    "SafetyInputError",
    "SimulatedErpWriter",
    "ThreeCComplaint",
    "ThreeCRule",
    "ThreeCTriageResult",
    "build_reply_draft",
    "screen_customer_message",
    "triage_3c_complaint",
)
