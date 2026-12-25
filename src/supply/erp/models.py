"""模拟 ERP 写入、回执与执行层视图的数据模型（T-309，FR-028、FR-029）。

Q-173：回执沿用 T-308 的 ``ErpReceipt``（po_id、approval_id、status 默认
``confirmed``、message 默认「模拟 ERP 写入成功」、erp_result），不另造重复结构。
Q-026：ERP 明确拒绝时保留拒绝回执与原审批，采购单记 failed；回执不明先按
原键核查。Q-053：回执不明时不释放采购意图。

执行层视图 ``OrderOverlay`` 只保存在本模块内存中，用于承载 T-308 公共接口
未提供的 failed 终态、修改数量后的 pending_approval 与执行回执；不修改
T-308 ``OrderService`` 的内部状态，也不访问其私有属性。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from supply.orders import ErpReceipt, PoStatus
from supply.policy import RiskLevel

#: Q-173：模拟 ERP 成功回执的默认消息。
DEFAULT_CONFIRMED_MESSAGE = "模拟 ERP 写入成功"

#: 修改数量重审的账本动作类型与结果（FR-029、FR-033）。
PO_MODIFY_ACTION = "po_modify"
PO_MODIFIED_OUTCOME = "modified"

#: 回执不明时的账本结果值：不标已执行，待同键核查。
ERP_WRITE_UNKNOWN_OUTCOME = "unknown"

#: 模拟 ERP 故障注入模式（仅本地测试替身使用）。
FAULT_REJECT = "reject"
FAULT_UNKNOWN_BEFORE_COMMIT = "unknown_before_commit"
FAULT_UNKNOWN_AFTER_COMMIT = "unknown_after_commit"
FAULT_MODES: frozenset[str] = frozenset(
    {FAULT_REJECT, FAULT_UNKNOWN_BEFORE_COMMIT, FAULT_UNKNOWN_AFTER_COMMIT}
)

#: 默认模拟 ERP 主数据中的供应商（Q-005 本地模拟；SUP-X 不在主数据）。
DEFAULT_MASTER_SUPPLIERS: tuple[str, ...] = ("SUP-B", "SUP-C")


class ErpError(Exception):
    """模拟 ERP 与执行服务失败的可读异常基类。"""


class ErpInputError(ErpError, ValueError):
    """输入或配置非法，拒绝执行且不产生 ERP 记录。"""


class ErpReceiptUnknown(ErpError):
    """模拟 ERP 回执不明（超时或响应丢失）：不标已执行，需同键核查。"""

    def __init__(self, message: str = "模拟 ERP 回执不明，结果待同键核查") -> None:
        if not isinstance(message, str) or not message.strip():
            message = "模拟 ERP 回执不明，结果待同键核查"
        super().__init__(message)


@dataclass(frozen=True)
class ErpRejectionDetail:
    """ERP 明确拒绝的结构化原因，保存在拒绝回执的 ``erp_result`` 中。"""

    reason_code: str
    message: str
    supplier_id: str | None = None
    qty: int | None = None
    idempotency_key: str | None = None


class ErpRejected(ErpError):
    """模拟 ERP 明确拒绝写入（供应商不在主数据、数量非法或规则拒绝）。"""

    def __init__(self, detail: ErpRejectionDetail) -> None:
        if not isinstance(detail, ErpRejectionDetail):
            raise ErpInputError("ERP 拒绝原因无效，须为 ErpRejectionDetail")
        self.detail = detail
        super().__init__(detail.message)

    @property
    def reason_code(self) -> str:
        return self.detail.reason_code

    @property
    def message(self) -> str:
        return self.detail.message


@dataclass(frozen=True)
class ErpOrderRecord:
    """模拟 ERP 中按幂等键仅生成一次的采购订单记录（FR-028）。"""

    po_no: str
    po_id: str
    approval_id: str
    idempotency_key: str
    supplier_id: str
    qty: int
    total: Decimal | None = None
    status: str = "confirmed"
    message: str = DEFAULT_CONFIRMED_MESSAGE
    created_at: datetime | None = None


@dataclass(frozen=True)
class OrderOverlay:
    """T-309 执行层叠加在 T-308 采购单快照上的状态与回执。

    ``approval_id`` 为当前生效审批单（修改数量重审后指向新审批单）；
    ``status`` / ``receipt`` 等仅在覆盖基础快照时写入视图。金额与数量
    不写回 T-308 内部状态，``OrderService.get`` 仍返回其原始快照。
    """

    po_id: str
    approval_id: str
    status: PoStatus | None = None
    receipt: ErpReceipt | None = None
    receipt_unknown: bool = False
    unknown_message: str | None = None
    qty: int | None = None
    total: Decimal | None = None
    risk_level: RiskLevel | None = None
    required_approvers: tuple[str, ...] | None = None
    suggestion_route: str | None = None
    revised: bool = False
    revision_count: int = 0


__all__ = [
    "DEFAULT_CONFIRMED_MESSAGE",
    "DEFAULT_MASTER_SUPPLIERS",
    "ERP_WRITE_UNKNOWN_OUTCOME",
    "ErpError",
    "ErpInputError",
    "ErpOrderRecord",
    "ErpReceipt",
    "ErpReceiptUnknown",
    "ErpRejected",
    "ErpRejectionDetail",
    "FAULT_MODES",
    "FAULT_REJECT",
    "FAULT_UNKNOWN_AFTER_COMMIT",
    "FAULT_UNKNOWN_BEFORE_COMMIT",
    "OrderOverlay",
    "PO_MODIFIED_OUTCOME",
    "PO_MODIFY_ACTION",
]
