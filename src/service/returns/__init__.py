"""src.service.returns：退货流程与售后四数字（FR-073、FR-074 / T-502）。

公开接口：
- ``track_rma``：输出 RMA 五阶段状态（申请、授权、收货、检验、处置）、
  订单与质检关联关系，以及彼此分离的退款记录与库存回补记录
  （FR-073、ACC-501、ACC-502）。缺少阶段记录时状态为空并说明，不推断。
- ``summarize_after_sales``：输出退货申请数、实收退货件数、退款金额、
  关闭工单数及各自来源与「不代表什么」说明；来源缺失时该数字为空并标注
  「来源缺失」（FR-074、ACC-503）。
- 数据对象均为冻结数据类，金额复用 T-101 精度口径（ADR-0002）；两个函数
  均为只读纯函数，不修改输入，可并发重入。

口径来源：S-001 §8.5.1、§8.5.2、§14.1.5；Q-005（D-001，ERP 本地模拟，
订单与退货数据解析后传入）；C-04（缺失不补 0、不推断）。
"""

from .after_sales import summarize_after_sales
from .models import (
    MISSING_SOURCE_MARK,
    NOT_REPRESENTING_CLOSED_TICKETS,
    NOT_REPRESENTING_RECEIVED_RETURNS,
    NOT_REPRESENTING_REFUND_AMOUNT,
    NOT_REPRESENTING_RETURN_REQUESTS,
    RMA_STAGES,
    RESTOCK_NONE,
    RESTOCK_RESTOCK,
    SOURCE_CUSTOMER_APPLICATION,
    SOURCE_CUSTOMER_SERVICE_STATUS,
    SOURCE_FUNDING_REFUND,
    SOURCE_STOCK_RESTOCK,
    SOURCE_WAREHOUSE_RECEIPT,
    STAGE_DONE,
    STAGE_PENDING,
    AfterSalesInputError,
    AfterSalesMetric,
    AfterSalesSources,
    AfterSalesSummary,
    FundingRefund,
    ReturnsError,
    RmaConflictError,
    RmaInputError,
    RmaRecord,
    RmaRefundAction,
    RmaRefundRecord,
    RmaRestockAction,
    RmaRestockRecord,
    RmaStageRecord,
    RmaStageStatus,
    RmaTrackingResult,
)
from .rma import track_rma

__all__ = [
    "MISSING_SOURCE_MARK",
    "NOT_REPRESENTING_CLOSED_TICKETS",
    "NOT_REPRESENTING_RECEIVED_RETURNS",
    "NOT_REPRESENTING_REFUND_AMOUNT",
    "NOT_REPRESENTING_RETURN_REQUESTS",
    "RMA_STAGES",
    "RESTOCK_NONE",
    "RESTOCK_RESTOCK",
    "SOURCE_CUSTOMER_APPLICATION",
    "SOURCE_CUSTOMER_SERVICE_STATUS",
    "SOURCE_FUNDING_REFUND",
    "SOURCE_STOCK_RESTOCK",
    "SOURCE_WAREHOUSE_RECEIPT",
    "STAGE_DONE",
    "STAGE_PENDING",
    "AfterSalesInputError",
    "AfterSalesMetric",
    "AfterSalesSources",
    "AfterSalesSummary",
    "FundingRefund",
    "ReturnsError",
    "RmaConflictError",
    "RmaInputError",
    "RmaRecord",
    "RmaRefundAction",
    "RmaRefundRecord",
    "RmaRestockAction",
    "RmaRestockRecord",
    "RmaStageRecord",
    "RmaStageStatus",
    "RmaTrackingResult",
    "summarize_after_sales",
    "track_rma",
]
