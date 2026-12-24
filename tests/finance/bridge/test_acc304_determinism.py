"""ACC-304：连续与并发各五次结果一致，未来汇率配置变化不改变历史结果。

验收原文（specs/assets/FR-043.yaml）：
对首批样例连续计算 5 次并同时发起 5 次并发计算，10 次输出的净销售、
贡献利润与贡献率完全一致；计算后修改未来汇率配置再计算，结果不变。
"""

import threading
from decimal import Decimal, Inexact, localcontext

from finance.basis import ExchangeRate
from finance.bridge import calculate_profit_bridge


def test_acc304_sequential_and_concurrent_results_are_identical(cny_amounts, sample_rate):
    def build():
        return calculate_profit_bridge(cny_amounts, sample_rate, as_of="2026-09-01")

    sequential = [build() for _ in range(5)]

    results = [None] * 5
    barrier = threading.Barrier(5)
    errors = []

    def worker(index):
        try:
            barrier.wait(timeout=5)
            results[index] = build()
        except BaseException as exc:  # pragma: no cover - 失败时帮助定位
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors
    assert all(result is not None for result in results)
    first = sequential[0]
    for result in sequential + results:
        assert result.net_sales == Decimal("850")
        assert result.contribution_profit == Decimal("300")
        assert result.contribution_rate == "35.29%"
        assert result.net_sales == first.net_sales
        assert result.contribution_profit == first.contribution_profit
        assert result.contribution_rate == first.contribution_rate
        assert result.to_dict() == first.to_dict()


def test_acc304_changing_future_rate_config_does_not_change_history(
    cny_amounts, sample_rate
):
    baseline = calculate_profit_bridge(cny_amounts, sample_rate, as_of="2026-09-01")
    future_before = ExchangeRate("7.2", "未来汇率配置", "2026-12-31")
    future_after = ExchangeRate("6.5", "未来汇率配置", "2027-01-01")
    today = ExchangeRate("6.8", "今日汇率配置", "2026-12-24")

    before = calculate_profit_bridge(
        cny_amounts,
        sample_rate,
        future_rate_config=future_before,
        today_rate_config=today,
        as_of="2026-09-01",
    )
    after = calculate_profit_bridge(
        cny_amounts,
        sample_rate,
        as_of="2026-09-01",
        future_rate_config=future_after,
        today_rate_config=ExchangeRate("7.5", "今日汇率配置", "2026-12-25"),
    )
    for result in (before, after):
        assert result.net_sales == Decimal("850")
        assert result.contribution_profit == Decimal("300")
        assert result.contribution_rate == "35.29%"
        assert result.cost_conversion.usd_cost == Decimal("200")
        assert result.to_dict() == baseline.to_dict()


def test_exchange_recalculation_is_independent_of_thread_decimal_context(cny_amounts):
    rate = ExchangeRate("6.5", "fixture", "2026-09-01")
    barrier = threading.Barrier(2)

    def calculate(precision):
        with localcontext() as ctx:
            ctx.prec = precision
            ctx.traps[Inexact] = precision == 3
            barrier.wait(timeout=5)
            return calculate_profit_bridge(
                cny_amounts, rate, baseline_rate="7", as_of="2026-09-01"
            ).to_dict()

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as executor:
        low, high = executor.map(calculate, (3, 65))

    assert low == high
    assert low["contribution_profit"] == "284.62"
    assert low["rate_impact"]["profit_difference"] == "15.38"
