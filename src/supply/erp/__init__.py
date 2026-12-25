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
- Q-174：取消不自动驳回审批单；原始审批路径取消后经守卫以 OrderStateError
  拦截，不写 ERP、不改审批状态、不追加账本；修改后新审批/旧审批引用与
  failed 单的守卫绕过见下方已知缺口。
- Q-026、Q-053：ERP 明确拒绝在本服务执行层视图记 failed 并保留原审批与
  拒绝回执；回执不明保留在途与采购意图（不释放），先按同键核查再复用或
  补写一次；拒绝与回执不明均不标已执行。T-308 基础状态同步缺口见下方。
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
4. 原始审批路径（未修改采购单）：取消后经 ``service.control.execute`` 或
   ``service.execute_approved`` 的写入由 T-308 守卫以 ``OrderStateError``
   拦截；存在在途 ERP 写入时不释放采购意图；回执不明时同样保留在途直至
   同键核查完成。
5. 本服务入口 ``ErpPurchaseService.execute`` 对取消（含修改后取消再批准）、
   failed 重试与重复调用先按执行层视图/唯一回执拦截或复用；同键并发仅一次
   模拟写入、账本仅一条成功 ``erp_write``、唯一回执，其余重复调用各记一条
   ``duplicate``；拒绝与回执不明都不标已执行。
6. 修改后驳回经本服务 ``reject`` 先拒绝当前新审批，再调用 T-308
   ``order_service.reject_po`` 同步基础状态为 rejected 并尝试释放意图；
   当驳回人对原审批链无节点授权时同步失败，基础状态保持 pending_approval。
7. 复核时检查本模块调用点与静态扫描测试：不出现 ``ControlPlane.execute(``
   未绑定调用、不访问非自身私有属性，且测试覆盖上述约束与已知缺口。

已知上游缺口（不在本任务修改范围，需授权修改 T-308；由
``tests/supply/erp/test_upstream_gaps.py`` 显式固定当前真实行为）。
以下绕过均指绕过本服务 ``ErpPurchaseService`` 前置检查、直接调用 Q-177 允许的
T-308 受控入口；经本服务 ``execute`` 的对应请求均按执行层视图拦截或复用回执：
- 缺口 A（修改后新审批守卫绕过）：T-308 控制面只按原审批引用映射守卫，
  修改后生成的 ``new_approval_id`` 未注册。复现：修改数量→取消→提交并批准
  新审批→直接 ``control.execute(new_approval_id, actor, erp_writer=...)``
  可绕过守卫写入 ERP（本服务 ``ErpPurchaseService.execute`` 仍拦截）。
- 缺口 B（旧审批引用绕过）：修改后旧审批仍为 APPROVED、基础 PO 仍为
  pending_approval。复现：修改数量后直接调用
  ``control.execute(old_approval_id, actor, erp_writer=...)`` 或
  ``order_service.execute_approved(po_id, actor, erp_writer=...)``，可按旧
  数量写入 ERP（本服务入口走当前新审批，不执行旧审批）。
- 缺口 C（failed 重试绕过与上游释放意图）：ERP 明确拒绝后本服务视图为
  failed，但 T-308 基础 PO 仍为 pending_approval、原审批仍为 APPROVED。
  复现一：失败后经 ``control.execute(old_approval_id, ...)`` 或
  ``order_service.execute_approved(po_id, ...)`` 再次写入并置基础 PO 为
  confirmed，本服务视图仍为 failed（本服务重复调用复用拒绝回执并记
  duplicate）。复现二：失败后直接调用上游 ``order_service.cancel_po`` 或
  ``order_service.reject_po``，均可把基础 PO 置 cancelled/rejected 并释放
  采购意图（``intent_released=True``），同 SKU/观察日/范围的新键草稿可再
  创建，而执行层视图仍为 failed（违反 Q-053 与 ACC-214 的 failed 终态不得
  释放意图；本服务入口 ``execution.cancel/reject/release_intent`` 已拦截）。
- 缺口 D（修改后确认单上游状态分叉与释放意图）：修改重审并成功写入后，本
  服务视图为 confirmed，但 ``order_service.get`` 仍为 pending_approval、
  erp_receipt 为空、``order_service.erp_writes`` 为 0。复现一：修改→提交并
  批准→执行成功后直接 ``order_service.cancel_po`` 可成功取消并释放采购意图，
  同 SKU/观察日/范围的新键草稿可再创建。复现二：直接
  ``order_service.reject_po`` 同样可驳回基础（历史旧审批）并释放意图、创建
  同意图新键草稿（T-309 新审批保持 EXECUTED），执行层视图仍为 confirmed。
  均违反 Q-053 与 ACC-025 的意图绑定；本服务入口 ``execution.cancel/reject``
  按视图状态拦截。
- 缺口 E（修改后驳回跨链同步）：修改后驳回同步依赖驳回人对原审批链也有
  节点授权。复现：低额原审批修改为高额多审后由财务/负责人驳回，
  ``order_service.reject_po`` 抛 PermissionDenied，基础状态保持
  pending_approval、意图无法释放（仅执行层视图置 rejected）。
- 缺口 F（T-308 公开接口缺失）：T-308 ``OrderService`` 未提供修改数量重审
  同步（更新 qty/total/risk/approval_id 并注册新审批映射）与 failed 终态
  迁移公开方法；本模块只能以执行层叠加视图承载，不改写 T-308 内部快照。

边界与剩余影响：
- 首版状态仅同进程内存保留（ADR-0001），重启丢失，不承诺跨重启恢复或审计。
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
    "原始审批路径取消后经守卫以 OrderStateError 禁止执行，不写 ERP、不改审批"
    "状态、不追加账本；修改后新审批/旧审批引用与 failed 单的直调绕过见已知缺口",
    "存在在途 ERP 写入或回执不明时不释放采购意图，取消仅在确认后释放；"
    "本服务入口对取消、修改后取消再批准与 failed 重试先拦截或复用回执",
    "同键并发只有一条成功 erp_write 与唯一回执，其余重复调用各留一条 duplicate",
    "ERP 明确拒绝在本服务视图记 failed 并保留审批与拒绝回执；T-308 基础状态"
    "同步缺口、failed 单上游 cancel_po/reject_po 释放意图缺口与拒绝/回执不明"
    "均不标已执行的规则见模块说明",
    "修改后驳回经 order_service.reject_po 同步 rejected 并释放意图；原审批链"
    "无节点授权时基础状态仍 pending（已知缺口）",
    "成功后不释放采购意图；保留原键、草稿、PO 与回执关联，核对全程账本；"
    "修改后确认单的上游 cancel_po/reject_po 释放意图与状态同步缺口已列明待授权修改 T-308",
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
