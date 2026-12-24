"""售后四数字：退货申请数、实收退货件数、退款金额、关闭工单数（FR-074 / ACC-503）。

四类数字来源不同，互不代表；某来源缺失时该数字为空并标注「来源缺失」，
不以其他数字代替（C-04）。只读纯函数，可并发重入。
"""

from __future__ import annotations

from finance.precision import money_result

from .models import (
    MISSING_SOURCE_MARK,
    NOT_REPRESENTING_CLOSED_TICKETS,
    NOT_REPRESENTING_RECEIVED_RETURNS,
    NOT_REPRESENTING_REFUND_AMOUNT,
    NOT_REPRESENTING_RETURN_REQUESTS,
    SOURCE_CUSTOMER_APPLICATION,
    SOURCE_CUSTOMER_SERVICE_STATUS,
    SOURCE_FUNDING_REFUND,
    SOURCE_WAREHOUSE_RECEIPT,
    AfterSalesInputError,
    AfterSalesMetric,
    AfterSalesSources,
    AfterSalesSummary,
    FundingRefund,
)


def _count_metric(
    name: str,
    value: int | None,
    source_fact: str,
    not_representing: str,
    missing_dataset: str,
    label: str,
) -> AfterSalesMetric:
    if value is None:
        return AfterSalesMetric(
            name=name,
            value=None,
            currency=None,
            display=None,
            source_fact=MISSING_SOURCE_MARK,
            not_representing=not_representing,
            missing_source=True,
            note=(
                f"{MISSING_SOURCE_MARK}：缺少{missing_dataset}，"
                f"{label}留空，不以其他数字代替"
            ),
        )
    return AfterSalesMetric(
        name=name,
        value=value,
        currency=None,
        display=str(value),
        source_fact=source_fact,
        not_representing=not_representing,
        missing_source=False,
        note=None,
    )


def _refund_metric(refund: FundingRefund | None) -> AfterSalesMetric:
    if refund is None:
        return AfterSalesMetric(
            name="refund_amount",
            value=None,
            currency=None,
            display=None,
            source_fact=MISSING_SOURCE_MARK,
            not_representing=NOT_REPRESENTING_REFUND_AMOUNT,
            missing_source=True,
            note=(
                f"{MISSING_SOURCE_MARK}：缺少资金退款数据，"
                "退款金额留空，不以其他数字代替"
            ),
        )
    return AfterSalesMetric(
        name="refund_amount",
        value=refund.amount,
        currency=refund.currency,
        display=f"{money_result(refund.amount).display} {refund.currency}",
        source_fact=SOURCE_FUNDING_REFUND,
        not_representing=NOT_REPRESENTING_REFUND_AMOUNT,
        missing_source=False,
        note=None,
    )


def summarize_after_sales(sources: AfterSalesSources) -> AfterSalesSummary:
    """按 FR-074 输出四类数字、来源事实与「不代表什么」说明。"""
    if not isinstance(sources, AfterSalesSources):
        raise AfterSalesInputError("售后数据必须是 AfterSalesSources")
    return AfterSalesSummary(
        return_requests=_count_metric(
            "return_requests",
            sources.return_requests,
            SOURCE_CUSTOMER_APPLICATION,
            NOT_REPRESENTING_RETURN_REQUESTS,
            "客户申请数据",
            "退货申请数",
        ),
        received_returns=_count_metric(
            "received_returns",
            sources.received_returns,
            SOURCE_WAREHOUSE_RECEIPT,
            NOT_REPRESENTING_RECEIVED_RETURNS,
            "仓库收货数据",
            "实收退货件数",
        ),
        refund_amount=_refund_metric(sources.refund),
        closed_tickets=_count_metric(
            "closed_tickets",
            sources.closed_tickets,
            SOURCE_CUSTOMER_SERVICE_STATUS,
            NOT_REPRESENTING_CLOSED_TICKETS,
            "客服状态数据",
            "关闭工单数",
        ),
    )
