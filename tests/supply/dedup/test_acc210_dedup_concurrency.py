"""T-302 ACC-210：并发同键同量共享唯一草稿，异键同意图不新建，并发异量仅一方成功。

依据：specs/assets/FR-022.yaml、specs/index.yaml T-302、
S-001 §8.2.4 FR-022、§9.2.7、§13.1、Q-028（单一采购意图与并发）、
ADR-0001（单进程短时写锁与原子发布）。

并发测试使用线程屏障同时发起请求，不使用顺序模拟。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

from access.scope import ControlledIdentity, Role
from supply.dedup import DraftStore, SubmitStatus

PLANNER = ControlledIdentity(identity_id="planner-1", role=Role.PLANNER, stores={"US-FC", "EU-FC", "SCOPE_TEST_SECRET"})
SKU = "SKU-001"
SCOPE = "US-FC"
OBSERVATION = date(2026, 9, 20)


def submit(
    store: DraftStore,
    *,
    key: str,
    qty: int,
    sku: str = SKU,
    observation_date: date = OBSERVATION,
    scope: str = SCOPE,
):
    return store.submit(
        PLANNER,
        idempotency_key=key,
        quantity=qty,
        sku=sku,
        observation_date=observation_date,
        scope=scope,
    )


def run_concurrently(actions):
    """用屏障让所有线程同一时刻发起请求，按原顺序返回结果。"""
    barrier = Barrier(len(actions))
    results: list[object] = [None] * len(actions)

    def worker(index: int) -> None:
        barrier.wait()
        results[index] = actions[index]()

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        list(pool.map(worker, range(len(actions))))
    return results


# ---------------------------------------------------------------------------
# ACC-210 第一部分：5 个并发同键同量请求共享唯一草稿
# ---------------------------------------------------------------------------


def test_acc210_five_concurrent_same_key_same_qty_share_one_draft(draft_store_factory):
    """同时以 K1 提交数量 240 共 5 次，草稿总数为 1 且 5 次返回同一 D1。"""
    store = draft_store_factory()
    results = run_concurrently([lambda: submit(store, key="K1", qty=240) for _ in range(5)])

    created = [r for r in results if r.status is SubmitStatus.CREATED]
    existing = [r for r in results if r.status is SubmitStatus.EXISTING]
    assert len(created) == 1
    assert len(existing) == 4
    draft_ids = {r.draft.draft_id for r in results}
    assert draft_ids == {"D1"}
    assert all(r.draft == created[0].draft for r in results)
    assert store.count(identity=PLANNER) == 1
    assert store.get("D1", identity=PLANNER).quantity == 240


# ---------------------------------------------------------------------------
# ACC-210 第二部分：异键同意图提示已有草稿且不新建
# ---------------------------------------------------------------------------


def test_acc210_different_key_same_intent_hints_existing_draft_without_creating(draft_store_factory):
    """以不同键 K2 对同一 SKU、观察日与范围提交，得到「已有草稿 D1」提示且不新建草稿。"""
    store = draft_store_factory()
    first = submit(store, key="K1", qty=240)
    assert first.draft.draft_id == "D1"

    duplicate = submit(store, key="K2", qty=240)

    assert duplicate.status is SubmitStatus.DUPLICATE_INTENT
    assert duplicate.draft == first.draft
    assert duplicate.message is not None
    assert "已有草稿 D1" in duplicate.message
    assert "另行确认" in duplicate.message
    assert store.count(identity=PLANNER) == 1
    assert [store.get("D1", identity=PLANNER)] == [first.draft]

    # 同一意图再次用 K2 提交仍不新建；K1 原数量重试仍返回同一 D1。
    again = submit(store, key="K2", qty=240)
    assert again.status is SubmitStatus.DUPLICATE_INTENT
    assert again.draft == first.draft
    retry = submit(store, key="K1", qty=240)
    assert retry.status is SubmitStatus.EXISTING
    assert retry.draft == first.draft
    assert store.count(identity=PLANNER) == 1


def test_acc210_different_key_same_intent_with_different_qty_still_does_not_create(draft_store_factory):
    """异键同意图即使数量不同，也只提示已有草稿，不新建（Q-028）。"""
    store = draft_store_factory()
    submit(store, key="K1", qty=240)

    duplicate = submit(store, key="K2", qty=230)

    assert duplicate.status is SubmitStatus.DUPLICATE_INTENT
    assert duplicate.draft is not None
    assert "已有草稿 D1" in duplicate.message
    assert store.count(identity=PLANNER) == 1
    assert store.get("D1", identity=PLANNER).quantity == 240


def test_duplicate_intent_is_scoped_by_sku_observation_date_and_scope(draft_store_factory):
    """SKU、观察日或补货范围任一不同即为不同采购意图，可各自建草稿。"""
    store = draft_store_factory()
    d1 = submit(store, key="K1", qty=240)
    d2 = submit(store, key="K2", qty=240, sku="SKU-002")
    d3 = submit(store, key="K3", qty=240, observation_date=date(2026, 9, 21))
    d4 = submit(store, key="K4", qty=240, scope="EU-FC")

    assert [d.status for d in (d1, d2, d3, d4)] == [SubmitStatus.CREATED] * 4
    assert [d.draft.draft_id for d in (d1, d2, d3, d4)] == ["D1", "D2", "D3", "D4"]
    assert store.count(identity=PLANNER) == 4


def test_same_key_with_different_intent_stops_as_conflict(draft_store_factory):
    """同一幂等键对应不同 SKU、观察日或范围时不得返回别的草稿或新建，按冲突停止。"""
    store = draft_store_factory()
    submit(store, key="K1", qty=240, sku=SKU)

    for kwargs in (
        {"sku": "SKU-002"},
        {"observation_date": date(2026, 9, 21)},
        {"scope": "EU-FC"},
    ):
        result = submit(store, key="K1", qty=240, **kwargs)
        assert result.status is SubmitStatus.STOPPED
        assert result.stop_reason == "idempotency_conflict"
        assert result.draft is None
        assert "D1" in result.message
        assert store.count(identity=PLANNER) == 1


# ---------------------------------------------------------------------------
# ACC-210 第三部分：并发 K1 提交 240 与 230 各 3 次，只有一方成功
# ---------------------------------------------------------------------------


def test_acc210_concurrent_same_key_mixed_quantities_only_one_wins(draft_store_factory):
    """并发 K1 提交 240 与 230 各 3 次，最终只有一个草稿且数量为其中一方；
    与最终数量不一致的请求均返回 idempotency_conflict。"""
    for _ in range(10):
        store = draft_store_factory()
        requests = [240, 240, 240, 230, 230, 230]
        results = run_concurrently(
            [lambda qty=qty: submit(store, key="K1", qty=qty) for qty in requests]
        )

        assert store.count(identity=PLANNER) == 1
        final = store.get("D1", identity=PLANNER)
        assert final is not None
        assert final.quantity in (240, 230)

        created = [r for r in results if r.status is SubmitStatus.CREATED]
        assert len(created) == 1
        assert created[0].draft.quantity == final.quantity

        for requested_qty, result in zip(requests, results):
            if requested_qty == final.quantity:
                assert result.status in (SubmitStatus.CREATED, SubmitStatus.EXISTING)
                assert result.draft == final
                assert result.stop_reason is None
            else:
                assert result.status is SubmitStatus.STOPPED
                assert result.stop_reason == "idempotency_conflict"
                assert result.draft is None
                assert str(final.quantity) in result.message
                assert str(requested_qty) in result.message

        conflicts = [r for r in results if r.status is SubmitStatus.STOPPED]
        assert len(conflicts) == 3


def test_acc210_concurrent_different_keys_same_intent_creates_single_draft(draft_store_factory):
    """不同幂等键对同一意图并发提交：只创建一个草稿，其余提示已有该草稿（Q-028）。"""
    store = draft_store_factory()
    keys = ["K1", "K2", "K3", "K4", "K5"]
    results = run_concurrently([lambda key=key: submit(store, key=key, qty=240) for key in keys])

    created = [r for r in results if r.status is SubmitStatus.CREATED]
    duplicates = [r for r in results if r.status is SubmitStatus.DUPLICATE_INTENT]
    assert len(created) == 1
    assert len(duplicates) == 4
    winner = created[0].draft
    assert store.count(identity=PLANNER) == 1
    assert store.get(winner.draft_id, identity=PLANNER) == winner
    for result in duplicates:
        assert result.draft == winner
        assert f"已有草稿 {winner.draft_id}" in result.message


def test_concurrent_submissions_on_distinct_intents_all_create(draft_store_factory):
    """不同 SKU、观察日与范围的并发请求互不影响，各自创建独立草稿。"""
    store = draft_store_factory()
    intents = [
        (f"K{index}", f"SKU-{index:03d}", date(2026, 9, 20 + index), "US-FC")
        for index in range(1, 6)
    ]
    results = run_concurrently(
        [
            lambda key=key, sku=sku, obs=obs, scope=scope: submit(
                store,
                key=key,
                qty=240,
                sku=sku,
                observation_date=obs,
                scope=scope,
            )
            for key, sku, obs, scope in intents
        ]
    )

    assert all(r.status is SubmitStatus.CREATED for r in results)
    assert store.count(identity=PLANNER) == 5
    assert sorted(r.draft.draft_id for r in results) == ["D1", "D2", "D3", "D4", "D5"]
