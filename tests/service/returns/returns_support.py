"""T-502 退货与售后测试辅助：构造 RMA 与售后来源夹具（脱敏数据）。"""

from __future__ import annotations

from decimal import Decimal

from service.returns import (
    AfterSalesSources,
    FundingRefund,
    RmaRecord,
    RmaRefundRecord,
    RmaRestockRecord,
    RmaStageRecord,
)


def stages_with_disposal_pending() -> list[RmaStageRecord]:
    """ACC-501 样例：申请、授权、收货、检验完成，处置待处理。"""
    return [
        RmaStageRecord("申请", "完成"),
        RmaStageRecord("授权", "完成"),
        RmaStageRecord("收货", "完成"),
        RmaStageRecord("检验", "完成"),
        RmaStageRecord("处置", "待处理"),
    ]


def acc501_rma(**overrides) -> RmaRecord:
    """订单 O1 的一条 RMA 记录，默认不带退款与库存回补记录。"""
    kwargs = {
        "rma_id": "RMA-O1-001",
        "order_no": "O1",
        "return_no": "RET-001",
        "stages": stages_with_disposal_pending(),
        "inspection_record": "INSP-001",
        "refund": None,
        "restock": None,
    }
    kwargs.update(overrides)
    return RmaRecord(**kwargs)


def acc502_rma(**overrides) -> RmaRecord:
    """ACC-502 样例：同一 RMA 已退款 30 USD，明确记录不补货。"""
    kwargs = {
        "rma_id": "RMA-O1-001",
        "order_no": "O1",
        "return_no": "RET-001",
        "stages": stages_with_disposal_pending(),
        "inspection_record": "INSP-001",
        "refund": RmaRefundRecord(amount=Decimal("30"), currency="USD"),
        "restock": RmaRestockRecord(action="无"),
    }
    kwargs.update(overrides)
    return RmaRecord(**kwargs)


def acc503_sources(**overrides) -> AfterSalesSources:
    """ACC-503 样例：申请 12 条、仓库收货 9 件、退款 300 USD、关闭工单 10 条。"""
    kwargs = {
        "return_requests": 12,
        "received_returns": 9,
        "refund": FundingRefund(amount=Decimal("300"), currency="USD"),
        "closed_tickets": 10,
    }
    kwargs.update(overrides)
    return AfterSalesSources(**kwargs)
