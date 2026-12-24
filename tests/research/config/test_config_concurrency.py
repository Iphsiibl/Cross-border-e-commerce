"""T-201 / FR-018 只读配置的并发加载、一致性与密钥隔离。"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import threading

from research.config import load_config

SECRET = "sk-concurrency-test-secret-77aa"


def test_concurrent_loads_do_not_share_state():
    margins = [str(value) for value in range(10, 41)]
    barrier = threading.Barrier(len(margins))

    def worker(margin):
        barrier.wait()
        config = load_config({"RESEARCH_TARGET_MARGIN": margin})
        return margin, config.target_profit_margin, config.display_values()["目标利润率"]

    with ThreadPoolExecutor(max_workers=len(margins)) as pool:
        results = list(pool.map(worker, margins))

    assert len(results) == len(margins)
    for margin, value, shown in results:
        assert value == Decimal(margin)
        assert shown == f"{margin}%"


def test_concurrent_reads_of_shared_config_are_consistent_and_do_not_leak_key():
    config = load_config(
        {"OPENAI_API_KEY": SECRET, "RESEARCH_TARGET_MARGIN": "30"}
    )
    workers = 32
    barrier = threading.Barrier(workers)

    def worker(_):
        barrier.wait()
        return (
            config.render(),
            config.llm_status().status.value,
            config.meets_profit_target("29.99"),
            config.read_api_key(),
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(worker, range(workers)))

    assert len(set(results)) == 1
    rendered, status, meets, key = results[0]
    assert SECRET not in rendered
    assert status == "已配置"
    assert meets is False
    assert key == SECRET


def test_repeated_loads_are_deterministic():
    env = {
        "RESEARCH_SITE": "US",
        "RESEARCH_CURRENCY": "USD",
        "RESEARCH_TARGET_MARGIN": "30",
        "RESEARCH_CACHE_TTL_HOURS": "6",
    }
    first = load_config(env)
    second = load_config(dict(env))
    assert first == second
    assert first.render() == second.render()
    assert first.target_profit_margin == Decimal("30")


def test_concurrent_mixed_valid_and_invalid_loads_isolate_failures():
    from research.config import ConfigError

    cases = [
        ("RESEARCH_TARGET_MARGIN", "30", True),
        ("RESEARCH_TARGET_MARGIN", "150", False),
        ("RESEARCH_CACHE_TTL_HOURS", "abc", False),
        ("RESEARCH_SITE", "UK", False),
        ("RESEARCH_CACHE_TTL_HOURS", "8", True),
        ("RESEARCH_CRAWLER_RETRIES", "2", True),
    ]
    barrier = threading.Barrier(len(cases))

    def worker(case):
        key, value, expected_ok = case
        barrier.wait()
        try:
            config = load_config({key: value})
        except ConfigError as exc:
            return case, False, exc.item
        return case, True, config.render()

    with ThreadPoolExecutor(max_workers=len(cases)) as pool:
        results = list(pool.map(worker, cases))

    for case, ok, detail in results:
        key, value, expected_ok = case
        assert ok is expected_ok, (case, detail)
        if expected_ok:
            assert "站点：US" in detail
        else:
            assert detail == key
