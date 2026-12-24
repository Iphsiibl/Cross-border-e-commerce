"""T-502 并发与只读边界测试（FR-073、FR-074：并发与副作用为只读）。

多线程同时计算同一输入结果一致且不修改输入；不同输入之间不共享可变状态；
结果对象不可变，可安全并发只读使用。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from decimal import Decimal
from threading import Barrier

import pytest

from service.returns import (
    AfterSalesSources,
    FundingRefund,
    RmaRefundRecord,
    RmaRestockRecord,
    RmaStageRecord,
    summarize_after_sales,
    track_rma,
)
from returns_support import acc502_rma, acc503_sources


def test_concurrent_track_rma_same_input_is_consistent_and_read_only():
    """8 个线程用线程屏障同时核算同一 RMA，结果一致且输入列表未被修改。"""
    stages = [
        RmaStageRecord("申请", "完成"),
        RmaStageRecord("授权", "完成"),
        RmaStageRecord("收货", "完成"),
        RmaStageRecord("检验", "完成"),
        RmaStageRecord("处置", "待处理"),
    ]
    snapshot = list(stages)
    record = acc502_rma(stages=stages)
    workers = 8
    barrier = Barrier(workers)

    def run():
        barrier.wait()
        return track_rma(record)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: run(), range(workers)))

    assert results == [results[0]] * workers
    assert results[0].stage_map == {
        "申请": "完成",
        "授权": "完成",
        "收货": "完成",
        "检验": "完成",
        "处置": "待处理",
    }
    assert results[0].refund_amount == Decimal("30")
    assert results[0].restock_action == "无"
    assert stages == snapshot


def test_concurrent_summarize_after_sales_is_consistent_and_read_only():
    """8 个线程用线程屏障同时汇总同一售后数据，四项指标与来源一致且互不污染。"""
    sources = acc503_sources()
    workers = 8
    barrier = Barrier(workers)

    def run():
        barrier.wait()
        return summarize_after_sales(sources)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: run(), range(workers)))

    assert results == [results[0]] * workers
    summary = results[0]
    assert summary.return_requests.value == 12
    assert summary.received_returns.value == 9
    assert summary.refund_amount.value == Decimal("300")
    assert summary.closed_tickets.value == 10
    assert summary.to_dict() == results[-1].to_dict()


def test_concurrent_mixed_inputs_do_not_share_state():
    """并发混合不同 RMA 与售后来源时，每个结果只对应自己的输入。"""
    workers = 8
    barrier = Barrier(workers)

    def work(index: int):
        barrier.wait()
        if index % 2 == 0:
            record = acc502_rma(
                rma_id=f"RMA-{index}",
                order_no=f"O{index}",
                refund=RmaRefundRecord(amount=Decimal(index), currency="USD"),
                restock=RmaRestockRecord(action="无"),
            )
            result = track_rma(record)
            return (
                "rma",
                index,
                result.rma_id,
                result.order_no,
                result.refund_amount,
                result.restock_action,
                result.restock.quantity if result.restock is not None else None,
            )
        sources = AfterSalesSources(
            return_requests=index,
            received_returns=index + 1,
            refund=None,
            closed_tickets=index + 2,
        )
        summary = summarize_after_sales(sources)
        return (
            "after",
            index,
            summary.return_requests.value,
            summary.received_returns.value,
            summary.refund_amount.value,
            summary.refund_amount.missing_source,
            summary.closed_tickets.value,
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(work, range(workers)))

    for kind, index, first, second, third, fourth, fifth in results:
        if kind == "rma":
            assert first == f"RMA-{index}"
            assert second == f"O{index}"
            assert third == Decimal(index)
            assert fourth == "无"
            assert fifth == 0
        else:
            assert first == index
            assert second == index + 1
            assert third is None
            assert fourth is True
            assert fifth == index + 2


def test_result_objects_are_immutable():
    """结果对象均为冻结数据类，外部赋值不能改写已输出数值。"""
    tracked = track_rma(acc502_rma())
    summary = summarize_after_sales(acc503_sources())
    with pytest.raises(FrozenInstanceError):
        tracked.rma_id = "RMA-X"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        tracked.stages[0].status = "完成"  # type: ignore[misc]
    assert tracked.refund is not None
    with pytest.raises(FrozenInstanceError):
        tracked.refund.amount = Decimal("1")  # type: ignore[misc]
    assert tracked.restock is not None
    with pytest.raises(FrozenInstanceError):
        tracked.restock.action = "回补"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        summary.return_requests = summary.received_returns  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        summary.refund_amount.value = None  # type: ignore[misc]


def test_funding_source_and_sources_objects_are_immutable():
    """售后来源对象构造后不可变，避免跨线程共享后被篡改。"""
    funding = FundingRefund(amount=Decimal("300"), currency="USD")
    sources = AfterSalesSources(
        return_requests=12,
        received_returns=9,
        refund=funding,
        closed_tickets=10,
    )
    with pytest.raises(FrozenInstanceError):
        funding.amount = Decimal("1")  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        sources.refund = None  # type: ignore[misc]
