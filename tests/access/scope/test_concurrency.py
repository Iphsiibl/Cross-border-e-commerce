"""并发场景：多个受保护操作同时发起，判定一致且拒绝路径无副作用。

身份与绑定表不可变，授权为纯判定，无共享可变状态；并发结果必须与串行一致。
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from src.access.scope import (
    Action,
    ControlledIdentity,
    IdentityRegistry,
    PermissionDenied,
    Role,
    authorize,
    filter_records,
)
from collections import namedtuple

Record = namedtuple("Record", ["store", "metric", "amount"])


def make_registry() -> IdentityRegistry:
    return IdentityRegistry(
        {
            "key-planner": ControlledIdentity(
                "id-planner", Role.PLANNER, frozenset({"STORE-A"})
            ),
            "key-buyer": ControlledIdentity(
                "id-buyer", Role.BUYER, frozenset({"STORE-A"})
            ),
            "key-viewer": ControlledIdentity(
                "id-viewer", Role.VIEWER, frozenset({"STORE-A"})
            ),
        }
    )


class FakeLedger:
    """模拟受保护写状态的账本，仅在授权通过后追加记录。"""

    def __init__(self):
        self.records = []
        self._lock = threading.Lock()

    def record(self, label):
        with self._lock:
            self.records.append(label)


def attempt(registry, ledger, key, action):
    """单个受保护操作：解析 → 授权 → 写账本。"""
    identity = registry.resolve(key)
    authorize(identity, action)
    ledger.record(f"{key}:{action.value}")
    return identity


class TestConcurrentAuthorization:
    def test_concurrent_mixed_operations_match_serial_outcomes(self):
        registry = make_registry()
        ledger = FakeLedger()
        requests = [
            ("key-planner", Action.RUN),
            ("key-viewer", Action.RUN),
            ("key-buyer", Action.APPROVE),
            ("key-planner", Action.READ),
            ("key-viewer", Action.READ),
            ("key-buyer", Action.RUN),
        ] * 4  # 24 个混合请求。

        expected = []
        serial_ledger = FakeLedger()
        for key, action in requests:
            try:
                attempt(registry, serial_ledger, key, action)
                expected.append("allowed")
            except PermissionDenied:
                expected.append("denied")

        barrier = threading.Barrier(len(requests))
        results = []
        # worker 数与请求数一致：所有请求越过同一个 barrier 真正同时发起。
        with ThreadPoolExecutor(max_workers=len(requests)) as pool:
            futures = []

            def run(pair):
                key, action = pair
                barrier.wait()
                try:
                    attempt(registry, ledger, key, action)
                    return "allowed"
                except PermissionDenied:
                    return "denied"

            for pair in requests:
                futures.append(pool.submit(run, pair))
            results = [future.result() for future in futures]

        assert results == expected
        assert sorted(ledger.records) == sorted(serial_ledger.records)

    def test_concurrent_denied_actions_leave_no_records(self):
        """16 个 viewer 运行请求并发全部拒绝，账本保持为空。

        必须取回每个 Future 的结果：异常会被 Future 吞掉，只提交不取结果时
        断言恒真。
        """
        registry = make_registry()
        ledger = FakeLedger()
        barrier = threading.Barrier(16)

        def run():
            barrier.wait()
            attempt(registry, ledger, "key-viewer", Action.RUN)

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(run) for _ in range(16)]

            denied = 0
            for future in futures:
                with pytest.raises(PermissionDenied):
                    future.result()
                denied += 1

        assert denied == 16
        assert ledger.records == []

    def test_concurrent_resolve_of_same_key_returns_same_identity(self):
        registry = make_registry()
        barrier = threading.Barrier(8)

        def resolve():
            barrier.wait()
            return registry.resolve("key-planner")

        with ThreadPoolExecutor(max_workers=8) as pool:
            identities = [future.result() for future in
                          [pool.submit(resolve) for _ in range(8)]]

        assert all(identity == identities[0] for identity in identities)
        assert identities[0].role is Role.PLANNER


class TestConcurrentScopedReads:
    def test_concurrent_filtered_reads_are_consistent(self):
        records = (
            Record("STORE-A", "sales_qty", 10),
            Record("STORE-B", "sales_qty", 7),
        )
        allowed = frozenset({"STORE-A"})
        barrier = threading.Barrier(8)

        def read():
            barrier.wait()
            return filter_records(records, allowed)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = [future.result() for future in
                       [pool.submit(read) for _ in range(8)]]

        assert results == [filter_records(records, allowed)] * 8
