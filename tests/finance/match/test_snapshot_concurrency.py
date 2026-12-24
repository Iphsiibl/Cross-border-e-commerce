"""Q-035 / ACC-313 并发：同一截点并发创建只产生一个快照，并发对账结果一致。"""

import threading

from finance.match import (
    OrderDetail,
    ReconciliationStore,
    SettlementDetail,
    reconcile_snapshot,
)


def _store():
    return ReconciliationStore(
        orders=[
            OrderDetail(
                "ORD-1",
                order_no="O1",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                expected_amount="600",
                rate_version="fee-v1",
            )
        ],
        settlements=[
            SettlementDetail(
                "SET-1",
                order_no="O1",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                amount="590",
                sign_semantics="收",
                rate_version="fee-v1",
            )
        ],
    )


def _run_concurrently(worker, count=8):
    barrier = threading.Barrier(count)
    outputs = [None] * count
    errors = []

    def target(index):
        try:
            barrier.wait()
            outputs[index] = worker()
        except BaseException as exc:  # pragma: no cover - 失败时带出线程异常
            errors.append(exc)

    threads = [threading.Thread(target=target, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    return outputs


def test_concurrent_same_cutoff_creates_single_snapshot():
    store = _store()
    snapshots = _run_concurrently(lambda: store.create_snapshot("2026-09-30"))
    ids = {snapshot.snapshot_id for snapshot in snapshots}
    assert len(ids) == 1
    assert len({id(snapshot) for snapshot in snapshots}) == 1
    assert store.snapshot_count == 1
    assert [len(snapshot.settlements) for snapshot in snapshots] == [1] * 8


def test_concurrent_reconcile_of_same_snapshot_is_consistent():
    store = _store()
    snapshot = store.create_snapshot("2026-09-30")
    results = _run_concurrently(lambda: reconcile_snapshot(snapshot).to_dict())
    first = results[0]
    assert all(result == first for result in results)
    assert first["snapshot_id"] == snapshot.snapshot_id
    assert first["differences"][0]["difference"] == "-10.00"


def test_concurrent_appends_are_all_captured_without_loss():
    store = _store()
    count = 8

    def worker_for(index):
        def append():
            store.append_settlement(
                SettlementDetail(
                    f"ADJ-{index}",
                    order_no="O1",
                    transaction_type="调整",
                    currency="USD",
                    period="2026-09",
                    amount=str(index + 1),
                    sign_semantics="收",
                    rate_version="fee-v1",
                )
            )
        return append

    barrier = threading.Barrier(count)
    errors = []

    def target(index):
        try:
            barrier.wait()
            worker_for(index)()
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=target, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    snapshot = store.create_snapshot("2026-10-01")
    assert len(snapshot.settlements) == 1 + count
    assert {f"ADJ-{i}" for i in range(count)} <= {
        item.record_id for item in snapshot.settlements
    }
    result = reconcile_snapshot(snapshot)
    assert len(result.unmatched) == count
