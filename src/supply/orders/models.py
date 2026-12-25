"""采购单数据模型、异常与审计记录（T-308，FR-027、FR-033、ADR-0004）。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from access.scope import ControlledIdentity
from access.scope.identity import StoreKey
from supply.dedup import Draft
from supply.policy import ApprovalNode, RiskLevel

MAX_STOP_MESSAGE_LENGTH = 500
MAX_STATUS_REASON_LENGTH = 200


class OrderError(Exception):
    """采购单操作失败的可读异常基类。"""


class OrderInputError(OrderError, ValueError):
    """输入或调用参数非法，拒绝执行且不产生写入。"""


class PoCreationError(OrderError):
    """采购单创建被拒绝（复核、幂等或策略原因）。"""


class OrderStoppedError(PoCreationError):
    """补货运行已停止，禁止继续创建采购单。"""


class OrderStateError(OrderError):
    """采购单状态不允许当前操作。"""


class PoStatus(StrEnum):
    """采购单状态（FR-029、FR-027 输出、Q-053 取消）。"""

    PENDING_APPROVAL = "pending_approval"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"


#: 有效采购单状态：占用采购意图（Q-053）。
ACTIVE_PO_STATUSES: frozenset[PoStatus] = frozenset(
    {PoStatus.PENDING_APPROVAL, PoStatus.CONFIRMED}
)

#: 可触发意图释放的状态：驳回或取消（Q-053）。
RELEASABLE_PO_STATUSES: frozenset[PoStatus] = frozenset(
    {PoStatus.REJECTED, PoStatus.CANCELLED}
)

#: 已终止的采购单状态：禁止再写入 ERP（FR-033、Q-053）。
TERMINATED_PO_STATUSES: frozenset[PoStatus] = frozenset(
    {PoStatus.REJECTED, PoStatus.CANCELLED, PoStatus.FAILED}
)

#: 取消采购单在动作账本中的动作类型与结果（FR-033）。
PO_CANCEL_ACTION = "po_cancel"
PO_CANCELLED_OUTCOME = "cancelled"


@dataclass(frozen=True)
class PurchaseOrder:
    """不可撤销的采购订单快照（FR-027 输出、§14.1.2 采购订单字段）。

    ``reversibility`` 固定为 ``False``；未批准前不写 ERP，``erp_receipt`` 为空。
    写入成功后状态进入 ``confirmed`` 并保存 ``erp_receipt``，此时不可取消且
    禁止释放采购意图。``erp_in_flight`` 标记是否有在途 ERP 写入，供 Q-053
    释放判断与 T-309 接入，不表示已发生写入。
    """

    po_id: str
    draft_id: str
    sku_key: str
    supplier_id: str
    qty: int
    unit_price: Decimal
    total: Decimal
    idempotency_key: str
    status: PoStatus
    approval_id: str
    scope: StoreKey
    observation_date: date
    risk_level: RiskLevel
    policy_version: str
    suggestion_route: str
    required_approvers: tuple[str, ...]
    reversibility: bool = False
    erp_receipt: object = None
    erp_in_flight: bool = False
    status_reason: str | None = None
    intent_released: bool = False
    created_at: datetime | None = None
    revised: bool = False
    receipt_unknown: bool = False

    @property
    def required_approver_labels(self) -> tuple[str, ...]:
        """按审批链顺序给出节点可读名称（采购经理、财务、负责人）。"""
        labels: list[str] = []
        for value in self.required_approvers:
            try:
                labels.append(ApprovalNode(value).label)
            except ValueError:
                labels.append(str(value))
        return tuple(labels)


@dataclass(frozen=True)
class PlannerReview:
    """计划员复核记录（Q-037、FR-027 异常与边界）。

    复核人须为持有对应店仓范围且可运行的计划员；``supplier_id`` / ``quantity``
    记录被复核的请求值，``erp_reviewed`` 表示已确认 ERP 数量差异对照。
    """

    reviewed_by: ControlledIdentity
    supplier_id: str | None = None
    quantity: int | None = None
    erp_reviewed: bool = False


@dataclass(frozen=True)
class ErpReceipt:
    """模拟 ERP 写入成功回执（FR-028、FR-029）。

    写入成功后采购单进入 ``confirmed`` 并保存回执；回执与审批引用、采购单号
    绑定，供状态流转与取消/释放拦截判断。
    """

    po_id: str
    approval_id: str
    status: str = "confirmed"
    message: str = "模拟 ERP 写入成功"
    erp_result: object = None


@dataclass(frozen=True)
class IntentRelease:
    """采购意图释放结果（Q-053）。"""

    released: bool
    message: str
    draft: Draft | None = None


@dataclass(frozen=True)
class StopAudit:
    """采购停止审计明细（ADR-0004）。

    T-307 的只追加账本记录公共字段；本模块按运行编号/账本记录号补齐停止原因、
    有序的其他命中与经过安全检查的提示，供只读回放。
    """

    run_id: str
    stop_reason: str
    other_reasons: tuple[str, ...]
    message: str
    approval_id: str | None = None
    ledger_record_id: str = ""
    created_at: datetime | None = None


def clean_text(value: object, label: str, *, max_length: int) -> str:
    """去掉控制字符、折叠空白并限制长度；空文本抛可读输入异常。"""
    if not isinstance(value, str) or not value.strip():
        raise OrderInputError(f"{label}必须是非空白文本")
    chars = [
        " " if (ord(char) < 32 or ord(char) == 127) else char
        for char in value
    ]
    cleaned = " ".join("".join(chars).split())
    if not cleaned:
        raise OrderInputError(f"{label}必须是非空白文本")
    if len(cleaned) > max_length:
        cleaned = cleaned[: max_length - 3] + "..."
    return cleaned


_SENSITIVE_STOP_DETAIL = re.compile(
    r"@|(?:\d[\s()+-]*){10}|密码|密钥|令牌|手机号|电话|邮箱|收货地址|"
    r"authorization|bearer\s|api[_ -]?key|token|password|secret|cookie",
    re.IGNORECASE,
)


def sanitize_stop_message(message: object) -> str:
    """先检查完整原文，避免截断后留下部分敏感信息。原因码单独保留。"""
    if isinstance(message, str) and _SENSITIVE_STOP_DETAIL.search(message):
        return "补货已停止，提示含敏感信息（已脱敏），请按停止原因复核"
    return clean_text(message, "停止结果可读提示 message", max_length=MAX_STOP_MESSAGE_LENGTH)


__all__ = [
    "ACTIVE_PO_STATUSES",
    "ErpReceipt",
    "IntentRelease",
    "MAX_STATUS_REASON_LENGTH",
    "MAX_STOP_MESSAGE_LENGTH",
    "OrderError",
    "OrderInputError",
    "OrderStateError",
    "OrderStoppedError",
    "PO_CANCEL_ACTION",
    "PO_CANCELLED_OUTCOME",
    "PlannerReview",
    "PoCreationError",
    "PoStatus",
    "PurchaseOrder",
    "RELEASABLE_PO_STATUSES",
    "StopAudit",
    "TERMINATED_PO_STATUSES",
    "clean_text",
    "sanitize_stop_message",
]
