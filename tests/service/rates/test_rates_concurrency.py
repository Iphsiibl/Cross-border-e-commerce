"""T-503 并发与只读边界测试（FR-076：并发与副作用为只读）。

多线程同时计算同一请求结果一致且不修改输入；不同样例之间不共享可变状态；
结果与请求对象不可变，可安全并发只读使用。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

from service.rates import TimeWindow, calculate_return_rate
from rates_support import bing_request, jia_request, yi_request


def test_concurrent_same_request_is_consistent_and_read_only():
    """8 个线程用线程屏障同时计算甲的退货率，结果一致。"""
    request = jia_request()
    workers = 8
    barrier = Barrier(workers)

    def run():
        barrier.wait()
        return calculate_return_rate(request)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: run(), range(workers)))

    assert results == [results[0]] * workers
    assert results[0].return_rate_display == "5.00%"
    assert results[0].to_dict() == results[-1].to_dict()


def test_concurrent_mixed_samples_do_not_share_state():
    """并发混合甲、乙、丙样例时，每个结果只对应自己的输入。"""
    workers = 9
    barrier = Barrier(workers)

    def work(index: int):
        barrier.wait()
        kind = index % 3
        if kind == 0:
            result = calculate_return_rate(jia_request(sku=f"SKU-JIA-{index}"))
            return ("jia", index, result.sku, result.return_rate_display, result.unknown)
        if kind == 1:
            result = calculate_return_rate(yi_request(sku=f"SKU-YI-{index}"))
            return ("yi", index, result.sku, result.return_rate_display, result.unknown)
        result = calculate_return_rate(bing_request(sku=f"SKU-BING-{index}"))
        return ("bing", index, result.sku, result.return_rate_display, result.unknown)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(work, range(workers)))

    for kind, index, sku, display, unknown in results:
        assert sku == f"SKU-{kind.upper()}-{index}"
        if kind == "jia":
            assert display == "5.00%"
            assert unknown is False
        elif kind == "yi":
            assert display == "50.00%"
            assert unknown is False
        else:
            assert display is None
            assert unknown is True


def test_concurrent_mismatch_and_mature_requests_do_not_leak():
    """窗口错位拒绝与已成熟正常计算并发执行时，互不污染结果与原因列表。"""
    workers = 8
    barrier = Barrier(workers)

    shifted_return_window = TimeWindow(date(2026, 9, 2), date(2026, 9, 30))

    def work(index: int):
        barrier.wait()
        if index % 2 == 0:
            request = jia_request(observation_cutoff=date(2026, 10, 30))
        else:
            # 窗口错位一天：退货窗口从 09-02 开始，与履约窗口不一致
            request = jia_request(
                return_window=shifted_return_window,
                observation_cutoff=date(2026, 10, 30),
            )
        result = calculate_return_rate(request)
        return (result.window_mismatch, result.return_rate_display, result.confidence, result.reasons)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(work, range(workers)))

    for index, (mismatch, display, confidence, reasons) in enumerate(results):
        if index % 2 == 0:
            assert mismatch is False
            assert display == "5.00%"
            assert confidence == "正常"
            assert reasons == ()
        else:
            assert mismatch is True
            assert display is None
            assert confidence == "未知"
            assert any("口径不一致" in reason for reason in reasons)
