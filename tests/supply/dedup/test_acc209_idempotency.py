"""T-302 ACC-209：同键同量共享草稿，同键异量停止，空键拒绝且无写入。

依据：specs/assets/FR-022.yaml、specs/index.yaml T-302、
S-001 §8.2.4 FR-022（L1199-1215）、§9.2.7（L2708-2715）、§13.1（L3071）、
docs/requirements/open-questions.md 的 Q-013、Q-028，
docs/architecture/decisions/0001-state-boundary.md（单进程内存状态与写锁）。
"""

from __future__ import annotations

from datetime import date

import pytest

from access.scope import ControlledIdentity, Role
from supply.dedup import DraftInputError, DraftStore, SubmitStatus

PLANNER = ControlledIdentity(identity_id="planner-1", role=Role.PLANNER, stores={"US-FC", "EU-FC", "SCOPE_TEST_SECRET"})
SKU = "SKU-001"
SCOPE = "US-FC"
OBSERVATION = date(2026, 9, 20)


def submit(
    store: DraftStore,
    *,
    key: object = "K1",
    qty: object = 240,
    identity: object = PLANNER,
    sku: object = SKU,
    observation_date: object = OBSERVATION,
    scope: object = SCOPE,
):
    """以默认 SKU、观察日与补货范围提交一次草稿请求。"""
    return store.submit(
        identity,
        idempotency_key=key,
        quantity=qty,
        sku=sku,
        observation_date=observation_date,
        scope=scope,
    )


def test_acc209_same_key_same_qty_returns_the_same_draft(draft_store_factory):
    """以 K1 提交 240 得到草稿 D1；再次以 K1 提交 240 返回同一 D1，草稿总数为 1。"""
    store = draft_store_factory()

    first = submit(store, key="K1", qty=240)
    assert first.status is SubmitStatus.CREATED
    assert first.draft is not None
    assert first.draft.draft_id == "D1"
    assert first.draft.idempotency_key == "K1"
    assert first.draft.sku == SKU
    assert first.draft.observation_date == OBSERVATION
    assert first.draft.scope == SCOPE
    assert first.draft.quantity == 240
    assert store.count(identity=PLANNER) == 1

    second = submit(store, key="K1", qty=240)
    assert second.status is SubmitStatus.EXISTING
    assert second.draft == first.draft
    assert second.draft.draft_id == "D1"
    assert second.stop_reason is None
    assert store.count(identity=PLANNER) == 1
    assert store.get("D1", identity=PLANNER) == first.draft


def test_acc209_same_key_different_qty_stops_and_reports_existing_quantity(draft_store_factory):
    """以 K1 提交 230 返回 idempotency_conflict，并指出已存在数量 240。"""
    store = draft_store_factory()
    created = submit(store, key="K1", qty=240)

    conflict = submit(store, key="K1", qty=230)
    assert conflict.status is SubmitStatus.STOPPED
    assert conflict.stop_reason == "idempotency_conflict"
    assert conflict.draft is None
    assert conflict.message is not None
    assert "idempotency_conflict" in conflict.message
    assert "240" in conflict.message
    assert "D1" in conflict.message

    # 停止不新建、不改写已有草稿。
    assert store.count(identity=PLANNER) == 1
    assert store.get("D1", identity=PLANNER) == created.draft
    assert store.get("D1", identity=PLANNER).quantity == 240


@pytest.mark.parametrize("different_qty", [1, 230, 241, 999])
def test_acc209_conflict_covers_any_different_quantity(different_qty, draft_store_factory):
    """同键任意不同数量都停止，不因大小或方向放行。"""
    store = draft_store_factory()
    submit(store, key="K1", qty=240)

    result = submit(store, key="K1", qty=different_qty)

    assert result.status is SubmitStatus.STOPPED
    assert result.stop_reason == "idempotency_conflict"
    assert str(different_qty) in result.message
    assert "240" in result.message
    assert store.count(identity=PLANNER) == 1


def test_acc209_empty_key_is_rejected_and_writes_no_draft(draft_store_factory):
    """幂等键为空时被拒绝并提示补充，不自动生成，也不产生草稿。"""
    store = draft_store_factory()

    for empty_key in ("", "   ", "\t\n", "\u3000", None, 123, ["K1"]):
        with pytest.raises(DraftInputError) as excinfo:
            submit(store, key=empty_key, qty=240)
        message = str(excinfo.value)
        assert "幂等键" in message
        assert "补充" in message
        assert store.count(identity=PLANNER) == 0

    # 空键被拒后不消耗草稿编号，下一份有效请求从 D1 开始。
    recovered = submit(store, key="K1", qty=240)
    assert recovered.status is SubmitStatus.CREATED
    assert recovered.draft.draft_id == "D1"


@pytest.mark.parametrize("key", ["K2", "K3", "other-key"])
def test_acc209_same_quantity_with_another_key_same_intent_does_not_create(key, draft_store_factory):
    """同 SKU、观察日与范围的另一幂等键不重复建单（Q-028）。"""
    store = draft_store_factory()
    submit(store, key="K1", qty=240)

    result = submit(store, key=key, qty=240)

    assert result.status is SubmitStatus.DUPLICATE_INTENT
    assert result.stop_reason is None
    assert result.draft is not None
    assert result.draft.draft_id == "D1"
    assert "已有草稿 D1" in result.message
    assert store.count(identity=PLANNER) == 1
