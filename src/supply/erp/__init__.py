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
- Q-174：取消不自动驳回审批单；取消后的采购单经守卫以 OrderStateError 拦截，
  不写 ERP、不改审批状态、不追加账本。
- Q-026、Q-053：ERP 明确拒绝记 failed 并保留原审批与拒绝回执；回执不明保留
  在途与采购意图（不释放），先按同键核查再复用或补写一次；拒绝与回执不明
  均不标已执行。
- Q-081、ADR-0004：成功写入只由 ``ControlPlane.execute`` 唯一追加一条
  ``erp_write``；重复请求复用唯一回执并各记录一条 ``duplicate``。
- FR-029、Q-026：修改已批准采购单数量会新建审批单、回到 pending_approval
  并须重新提交逐节点审批（记录 ``po_modify``）；旧审批单保留为历史。

Q-177 硬性接入约束（复核清单）：
1. 采购单 ERP 写入只经已绑定守卫的 ``service.control.execute(...)`` 或
   ``service.execute_approved(...)``；禁止直接调用未绑定的基类方法，例如
   ``ControlPlane.execute(service.control, ...)``。
2. 禁止访问或改写 T-308 / T-307 的私有属性来绕过守卫或改写状态；本模块
   仅用公开接口与自身执行层视图 ``OrderOverlay`` 承载 failed 与修改重审。
3. ``OrderService`` 拒绝普通 ``ControlPlane``；控制面 ERP 写入钩子与草稿
   释放守卫只绑定一次，重复绑定或由第二个服务接管一律抛 ``OrderInputError``。
4. 取消（含修改后取消）后经守卫禁止执行；存在在途 ERP 写入时不释放采购
   意图；回执不明时同样保留在途直至同键核查完成。
5. 同键并发仅一次模拟写入、账本仅一条成功 ``erp_write``、唯一回执，其余
   重复调用各记一条 ``duplicate``；拒绝与回执不明都不标已执行。
6. 复核时检查本模块调用点与静态扫描测试：不出现 ``ControlPlane.execute(``
   未绑定调用、不访问非自身私有属性，且测试覆盖上述全部约束。

边界与剩余影响：
- 首版状态仅同进程内存保留（ADR-0001），重启丢失，不承诺跨重启恢复或审计。
- T-308 ``OrderService`` 的公开接口未提供 failed 终态迁移与修改数量重审；
  本模块在执行层叠加视图返回 failed / confirmed / 修改后的 pending_approval，
  不改写 T-308 内部快照（T-308 的 ``get`` 对 failed/修改场景仍返回其原有
  快照）。已在最终交付说明中登记该接口缺口及后续授权建议。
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
    "取消后经守卫以 OrderStateError 禁止执行，不写 ERP、不改审批状态、不追加账本",
    "存在在途 ERP 写入或回执不明时不释放采购意图，取消仅在确认后释放",
    "同键并发只有一条成功 erp_write 与唯一回执，其余重复调用各留一条 duplicate",
    "ERP 明确拒绝记 failed 并保留审批与拒绝回执；拒绝与回执不明均不标已执行",
    "成功后不释放采购意图；保留原键、草稿、PO 与回执关联，核对全程账本",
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
