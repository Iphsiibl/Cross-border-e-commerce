"""创建待批采购单（T-308，FR-027、ACC-014、ACC-212、ACC-213）。

公开接口：
- ``OrderService``：以已通过 FR-022 幂等校验的草稿创建待批采购单，路由
  FR-030 风险分级、FR-031 策略判定、FR-032 审批单与 FR-033 账本；支持驳回/
  取消后的意图释放、在途 ERP 写入登记与 ADR-0004 停止审计。
- 数据：``PurchaseOrder`` / ``PoStatus`` / ``PlannerReview`` /
  ``IntentRelease`` / ``StopAudit``。
- 存储：``ReleasableDraftStore`` 在 T-302 草稿去重上支持按 Q-053 释放采购意图。
- 异常：``OrderError`` / ``OrderInputError`` / ``PoCreationError`` /
  ``OrderStoppedError`` / ``OrderStateError``；权限拒绝复用 T-301 的
  ``PermissionDenied``（缺 ERP 映射为 ``MissingErpMapping``）。

口径摘要：
- 任何金额的 PO 都必须审批（``auto`` 标注不授予采购执行权）；未批准前不写
  ERP。创建审批单时传入 PO 店仓范围，控制面绑定受控 ERP 授权表（Q-074）。
- 供应商/数量与草稿不一致或 ERP 对照待复核时，须计划员复核记录；复核后仍
  须审批（Q-037）。
- 同键重复创建返回同一 PO，并发同键只产生一个 PO；转 PO 后意图继续占用，
  驳回/取消仅在无有效 PO 且在途写入为空时释放（Q-053）。
- 写入 ERP 成功后采购单进入 ``confirmed`` 并记录 ``ErpReceipt``；已确认、
  审批已执行或已写 ERP 的采购单不可取消，也不得释放采购意图（FR-028、FR-029）。
- 停止审计保留 ``stop_reason``、有序 ``other_reasons`` 与安全检查后的
  ``message``，停止不产生草稿、PO 或 ERP 写入（ADR-0004）。

接入约束：
- 采购单 ERP 写入必须调用 ``service.control.execute(...)`` 或
  ``service.execute_approved(...)``，不得直接调用未绑定的基类方法或访问
  私有属性；控制面钩子与草稿释放守卫只绑定一次，不得由第二个服务接管。
- ``ReleasableDraftStore.release_intent`` 必须显式提供草稿编号；释放意图应
  经 ``OrderService.release_intent``，公开 ``service.drafts`` 仅用于查询。
"""

from .control import OrderControlPlane
from .models import (
    ACTIVE_PO_STATUSES,
    MAX_STATUS_REASON_LENGTH,
    MAX_STOP_MESSAGE_LENGTH,
    PO_CANCEL_ACTION,
    PO_CANCELLED_OUTCOME,
    RELEASABLE_PO_STATUSES,
    TERMINATED_PO_STATUSES,
    ErpReceipt,
    IntentRelease,
    OrderError,
    OrderInputError,
    OrderStateError,
    OrderStoppedError,
    PlannerReview,
    PoCreationError,
    PoStatus,
    PurchaseOrder,
    StopAudit,
    clean_text,
    sanitize_stop_message,
)
from .service import OrderService
from .store import ReleasableDraftStore

__all__ = [
    "ACTIVE_PO_STATUSES",
    "ErpReceipt",
    "IntentRelease",
    "MAX_STATUS_REASON_LENGTH",
    "MAX_STOP_MESSAGE_LENGTH",
    "PO_CANCEL_ACTION",
    "PO_CANCELLED_OUTCOME",
    "OrderControlPlane",
    "OrderError",
    "OrderInputError",
    "OrderService",
    "OrderStateError",
    "OrderStoppedError",
    "PlannerReview",
    "PoCreationError",
    "PoStatus",
    "PurchaseOrder",
    "RELEASABLE_PO_STATUSES",
    "ReleasableDraftStore",
    "StopAudit",
    "TERMINATED_PO_STATUSES",
    "clean_text",
    "sanitize_stop_message",
]
