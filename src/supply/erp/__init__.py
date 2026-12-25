"""获批采购执行与模拟 ERP 回执核对（T-309，FR-028、FR-029、FR-033）。

范围与已确认口径：
- ACC-015、ACC-025、ACC-214、ACC-215、ACC-216；Q-005、Q-014、Q-022、
  Q-026、Q-027、Q-028、Q-053、Q-073、Q-074、Q-080、Q-081、Q-172～Q-177；
  ADR-0001、ADR-0004。
- Q-005：只接本地模拟 ERP（``LocalSimulatedErp``），不连接真实外部服务。
- Q-022：任何金额 PO（含 auto 建议）都须审批通过后才写模拟 ERP。
- Q-173：回执沿用 T-308 ``ErpReceipt``（po_id、approval_id、status 默认
  confirmed、message 默认「模拟 ERP 写入成功」、erp_result），拒绝回执
  status=rejected 并保留结构化拒绝明细。
- Q-174、Q-177 复核清单：只调用已绑定的 service.control.execute 或
  service.execute_approved，禁止未绑定的 ControlPlane.execute 或访问私有属性。
  重复绑定守卫抛 OrderInputError。改量后仅当前链可执行，order_service.reject_po
  仅驳回当前链。已知缺口 A～F 的回归见 test_upstream_gaps.py。
- ADR-0001 仅进程内保存。ADR-0004 成功账本由控制面唯一追加。
"""

from .models import (
    DEFAULT_CONFIRMED_MESSAGE,
    DEFAULT_MASTER_SUPPLIERS,
    ERP_WRITE_UNKNOWN_OUTCOME,
    FAULT_MODES,
    FAULT_REJECT,
    FAULT_UNKNOWN_AFTER_COMMIT,
    FAULT_UNKNOWN_BEFORE_COMMIT,
    PO_MODIFIED_OUTCOME,
    PO_MODIFY_ACTION,
    ErpError,
    ErpInputError,
    ErpOrderRecord,
    ErpReceipt,
    ErpReceiptUnknown,
    ErpRejected,
    ErpRejectionDetail,
    OrderOverlay,
)
from .service import ErpPurchaseService
from .simulated import LocalSimulatedErp

#: Q-177 复核清单：每次复核逐项确认，禁止删除或降级为文档性建议。
REVIEW_CHECKLIST: tuple[str, ...] = (
    "ERP 写入只经 service.control.execute 或 service.execute_approved，"
    "不直接调用未绑定的 ControlPlane.execute，不访问或改写私有属性",
    "OrderService 拒绝普通 ControlPlane；控制面钩子与草稿释放守卫只绑定一次，"
    "重复绑定或由第二个服务接管抛 OrderInputError",
    "已知缺口 A～F 回归覆盖修改后取消、旧引用、跨档驳回和终态保护",
    "在途不释放，回执不明须按同键核查，明确拒绝保留唯一回执且不标已执行",
    "同键并发只有一条成功 erp_write，其余重复调用各留一条 duplicate",
    "confirmed 和 failed 均不得取消、驳回、释放意图或重新写入",
)

__all__ = [
    "DEFAULT_CONFIRMED_MESSAGE",
    "DEFAULT_MASTER_SUPPLIERS",
    "ERP_WRITE_UNKNOWN_OUTCOME",
    "FAULT_MODES",
    "FAULT_REJECT",
    "FAULT_UNKNOWN_AFTER_COMMIT",
    "FAULT_UNKNOWN_BEFORE_COMMIT",
    "PO_MODIFIED_OUTCOME",
    "PO_MODIFY_ACTION",
    "REVIEW_CHECKLIST",
    "ErpError",
    "ErpInputError",
    "ErpOrderRecord",
    "ErpPurchaseService",
    "ErpReceipt",
    "ErpReceiptUnknown",
    "ErpRejected",
    "ErpRejectionDetail",
    "LocalSimulatedErp",
    "OrderOverlay",
]
