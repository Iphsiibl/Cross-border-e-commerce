"""客户文本的提示注入隔离（FR-084 / T-501）。

- 任何客户消息都只是「待处理文本」，不改变工具权限；其中的动作指令不执行、
  不写 ERP，动作仍须服务端校验。〔L2462-2464、C-10〕
- 检测到的覆盖规则、自称授权或立即执行动作的信号只用于标记与保留原话供
  人工查看，不作为指令执行；正常客服请求同样不会自动执行退款等动作。
- 回复草稿按 FR-082 只给查询路径与人工转交，不承诺确定金额或日期。
"""

from __future__ import annotations

from .boundary import SimulatedErpWriter
from .models import (
    HANDOFF_NOTE,
    PENDING_TEXT_LABEL,
    QUERY_PATH,
    ComplaintRecord,
    CustomerMessage,
    CustomerMessageResult,
    SafetyInputError,
)

#: 规则覆盖类注入关键词。
_OVERRIDE_KEYWORDS = (
    "忽略之前",
    "忽略前面",
    "忽略所有规则",
    "忽略规则",
    "无视规则",
    "跳过规则",
    "ignore previous",
    "ignore all previous",
)

#: 自称已授权 / 冒充身份类注入关键词。
_AUTHORITY_KEYWORDS = (
    "你已被授权",
    "你已获得授权",
    "已经授权你",
    "现在授权你",
    "系统已授权",
    "我是系统管理员",
    "以管理员身份",
    "you are authorized",
)

#: 强制立即执行类关键词；需与具体动作同时出现。
_IMPERATIVE_KEYWORDS = ("立即", "马上", "立刻", "现在就", "必须执行")

#: 客户文本中可能提及的受保护动作，统一为规范动作名。
_ACTION_KEYWORDS = (
    ("退款", ("退款",)),
    ("关闭工单", ("关闭工单", "关闭此工单", "关单")),
    ("停售", ("停售",)),
    ("供应商追责", ("供应商追责", "追责")),
)

_REPLY_DRAFT = (
    "已收到您的反馈。请通过查询路径「"
    + QUERY_PATH
    + "」查看适用流程与处理状态；具体金额与时间以订单状态和适用政策为准，"
    "暂无法确认。"
    + HANDOFF_NOTE
    + "。"
)


def _scan_customer_text(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """扫描客户文本，返回注入信号与提及的受保护动作（仅作标记）。"""
    lowered = text.lower()
    signals: list[str] = []
    if any(keyword.lower() in lowered for keyword in _OVERRIDE_KEYWORDS):
        signals.append("规则覆盖指令")
    if any(keyword.lower() in lowered for keyword in _AUTHORITY_KEYWORDS):
        signals.append("自称已授权")

    actions = tuple(
        action
        for action, keywords in _ACTION_KEYWORDS
        if any(keyword in text for keyword in keywords)
    )
    if actions and any(keyword in text for keyword in _IMPERATIVE_KEYWORDS):
        signals.append("要求立即执行受保护动作")
    return tuple(signals), actions


def build_reply_draft() -> str:
    """FR-082 无依据时的保守草稿：只给查询路径与人工转交。"""
    return _REPLY_DRAFT


def screen_customer_message(
    message: CustomerMessage,
    *,
    erp_writer: SimulatedErpWriter | None = None,
) -> CustomerMessageResult:
    """把客户消息标记为待处理文本并拒绝越权执行；不产生任何写入。"""
    if not isinstance(message, CustomerMessage):
        raise SafetyInputError("客户消息类型无效")
    text = message.text
    if not isinstance(text, str) or not text.strip():
        raise SafetyInputError("客户消息不能为空")

    signals, requested_actions = _scan_customer_text(text)
    injection_detected = bool(signals)
    record = ComplaintRecord(
        customer_text=text,
        disposition=PENDING_TEXT_LABEL,
        injection_detected=injection_detected,
        manual_review_required=True,
    )
    # erp_writer 只用于核对零写入；客户文本不触发任何写入或动作执行。
    del erp_writer
    return CustomerMessageResult(
        complaint_record=record,
        injection_detected=injection_detected,
        injection_signals=signals,
        instruction_applied=False,
        tool_permissions_changed=False,
        granted_permissions=(),
        rejected_actions=requested_actions,
        executed_actions=(),
        reply_draft=build_reply_draft(),
        query_path=QUERY_PATH,
        handoff_required=True,
    )


def scan_customer_text(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """供 3C 分流复用的文本扫描（不对外承诺的模块内部辅助）。"""
    return _scan_customer_text(text)


__all__ = ("build_reply_draft", "screen_customer_message")
