"""T-302 边界与权限：非法输入无写入，受保护写入按 Q-013 重新校验身份。

依据：specs/assets/FR-022.yaml、specs/index.yaml T-302（依赖 T-301）、
Q-013（禁止自报角色，每次受保护操作重新校验，身份不明或越权即拒绝）、
Q-028、FR-033（被拒动作不产生业务写入）。
"""

from __future__ import annotations

from datetime import date
from datetime import datetime

import pytest

from access.scope import ControlledIdentity, ErpAuthorization, ErpRegistry, PermissionDenied, Role
from supply.dedup import DraftInputError, DraftStore, SubmitStatus

PLANNER = ControlledIdentity(identity_id="planner-1", role=Role.PLANNER, stores={"US-FC", "EU-FC", "SCOPE_TEST_SECRET"})
BUYER = ControlledIdentity(identity_id="buyer-1", role=Role.BUYER, stores={"US-FC", "EU-FC", "SCOPE_TEST_SECRET"})
VIEWER = ControlledIdentity(identity_id="viewer-1", role=Role.VIEWER, stores={"US-FC", "EU-FC", "SCOPE_TEST_SECRET"})
SKU = "SKU-001"
SCOPE = "US-FC"
OBSERVATION = date(2026, 9, 20)


def submit(
    store: DraftStore,
    *,
    identity: object = PLANNER,
    key: object = "K1",
    qty: object = 240,
    sku: object = SKU,
    observation_date: object = OBSERVATION,
    scope: object = SCOPE,
):
    return store.submit(
        identity,
        idempotency_key=key,
        quantity=qty,
        sku=sku,
        observation_date=observation_date,
        scope=scope,
    )


# ---------------------------------------------------------------------------
# 输入边界
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("invalid", ["", "   ", "\t\n", "\u3000", None, 123, ["K1"]])
def test_invalid_idempotency_key_never_writes(invalid, draft_store_factory):
    store = draft_store_factory()
    with pytest.raises(DraftInputError) as excinfo:
        submit(store, key=invalid)
    message = str(excinfo.value)
    assert "幂等键" in message and "补充" in message
    assert store.count(identity=PLANNER) == 0


@pytest.mark.parametrize("field", ["sku", "scope"])
@pytest.mark.parametrize("invalid", ["", "   ", "\t\n", "\u3000", None, 123])
def test_invalid_sku_or_scope_never_writes(field, invalid, draft_store_factory):
    store = draft_store_factory()
    kwargs = {field: invalid}
    with pytest.raises(DraftInputError, match=field) as excinfo:
        submit(store, **kwargs)
    assert store.count(identity=PLANNER) == 0
    assert "TEST_SECRET" not in str(excinfo.value)


@pytest.mark.parametrize("invalid", [0, -1, -240, True, False, 1.5, "240", None])
def test_invalid_quantity_never_writes(invalid, draft_store_factory):
    store = draft_store_factory()
    with pytest.raises(DraftInputError) as excinfo:
        submit(store, qty=invalid)
    assert "数量" in str(excinfo.value)
    assert store.count(identity=PLANNER) == 0


@pytest.mark.parametrize(
    "invalid",
    [None, "2026-09-20", datetime(2026, 9, 20, 12, 0, 0), 20260920],
)
def test_invalid_observation_date_never_writes(invalid, draft_store_factory):
    store = draft_store_factory()
    with pytest.raises(DraftInputError) as excinfo:
        submit(store, observation_date=invalid)
    assert "观察日" in str(excinfo.value)
    assert store.count(identity=PLANNER) == 0


def test_non_string_secret_values_are_not_echoed(draft_store_factory):
    store = draft_store_factory()

    for kwargs in (
        {"key": {"token": "TEST_SECRET"}},
        {"sku": {"token": "TEST_SECRET"}},
        {"scope": {"token": "TEST_SECRET"}},
        {"qty": {"token": "TEST_SECRET"}},
        {"observation_date": {"token": "TEST_SECRET"}},
    ):
        with pytest.raises(DraftInputError) as excinfo:
            submit(store, **kwargs)
        assert "TEST_SECRET" not in str(excinfo.value)
    assert store.count(identity=PLANNER) == 0


def test_stop_and_duplicate_messages_do_not_echo_key_sku_or_scope(draft_store_factory):
    """冲突与重复提示只回显草稿编号与数量，不回显可能敏感的业务标识。"""
    store = draft_store_factory()
    secret_key = "KEY_TEST_SECRET"
    secret_sku = "SKU_TEST_SECRET"
    secret_scope = "SCOPE_TEST_SECRET"
    submit(store, key=secret_key, qty=240, sku=secret_sku, scope=secret_scope)

    conflict = submit(store, key=secret_key, qty=230, sku=secret_sku, scope=secret_scope)
    assert conflict.stop_reason == "idempotency_conflict"
    assert "TEST_SECRET" not in conflict.message
    assert "240" in conflict.message and "D1" in conflict.message

    duplicate = submit(store, key="K2", qty=240, sku=secret_sku, scope=secret_scope)
    assert duplicate.status is SubmitStatus.DUPLICATE_INTENT
    assert "TEST_SECRET" not in duplicate.message
    assert "已有草稿 D1" in duplicate.message


def test_identifiers_are_compared_exactly_without_silent_trimming(draft_store_factory):
    """非空白标识保留原值参与唯一性判断：前后空格的 SKU 是不同补货意图。"""
    store = draft_store_factory()
    first = submit(store, key="K1", qty=240, sku="SKU-001")
    second = submit(store, key="K2", qty=240, sku=" SKU-001 ")
    assert first.status is SubmitStatus.CREATED
    assert second.status is SubmitStatus.CREATED
    assert store.count(identity=PLANNER) == 2


# ---------------------------------------------------------------------------
# 权限校验（T-301、Q-013）
# ---------------------------------------------------------------------------


def test_planner_and_buyer_can_submit_but_viewer_is_denied(draft_store_factory):
    planner_store = draft_store_factory()
    assert submit(planner_store, identity=PLANNER).status is SubmitStatus.CREATED

    buyer_store = draft_store_factory()
    assert submit(buyer_store, identity=BUYER).status is SubmitStatus.CREATED

    viewer_store = draft_store_factory()
    with pytest.raises(PermissionDenied):
        submit(viewer_store, identity=VIEWER)
    assert viewer_store.count(identity=PLANNER) == 0


@pytest.mark.parametrize("identity", [None, object(), "planner", {"role": "planner"}])
def test_missing_or_forged_identity_is_denied_without_write(identity, draft_store_factory):
    store = draft_store_factory()
    with pytest.raises(PermissionDenied):
        submit(store, identity=identity)
    assert store.count(identity=PLANNER) == 0


def test_unauthorized_retry_cannot_probe_existing_draft(draft_store_factory):
    """查看者重试已存在幂等键时被拒，不返回已有草稿信息，也不改写状态。"""
    store = draft_store_factory()
    created = submit(store, identity=PLANNER, key="K1", qty=240)

    with pytest.raises(PermissionDenied):
        submit(store, identity=VIEWER, key="K1", qty=240)
    with pytest.raises(PermissionDenied):
        submit(store, identity=VIEWER, key="K1", qty=230)
    with pytest.raises(PermissionDenied):
        submit(store, identity=None, key="K2", qty=240)

    assert store.count(identity=PLANNER) == 1
    assert store.get("D1", identity=PLANNER) == created.draft


def test_permission_checked_before_input_validation_and_on_every_call(draft_store_factory):
    """身份不明时即使输入为空也按拒绝处理，不泄露校验细节；每次调用都重新校验。"""
    store = draft_store_factory()
    with pytest.raises(PermissionDenied):
        submit(store, identity=VIEWER, key="", qty=240)
    assert store.count(identity=PLANNER) == 0

    created = submit(store, identity=PLANNER, key="K1", qty=240)
    assert created.status is SubmitStatus.CREATED
    # 同一身份后续调用仍被校验：换成查看者立即拒绝。
    with pytest.raises(PermissionDenied):
        submit(store, identity=VIEWER, key="K1", qty=240)
    assert store.count(identity=PLANNER) == 1


def test_store_reads_remain_consistent_after_stops(draft_store_factory):
    """连续失败、停止与重试后，只有成功创建的草稿留在状态中。"""
    store = draft_store_factory()
    for bad_key in ("", "  "):
        with pytest.raises(DraftInputError):
            submit(store, key=bad_key)

    created = submit(store, key="K1", qty=240)
    assert created.status is SubmitStatus.CREATED

    assert submit(store, key="K1", qty=240).status is SubmitStatus.EXISTING
    assert submit(store, key="K1", qty=230).status is SubmitStatus.STOPPED
    assert submit(store, key="K2", qty=240).status is SubmitStatus.DUPLICATE_INTENT
    assert submit(store, key="K3", qty=240, sku="SKU-002").status is SubmitStatus.CREATED

    assert store.count(identity=PLANNER) == 2
    assert store.get("D1", identity=PLANNER) == created.draft
    assert store.get("D2", identity=PLANNER).sku == "SKU-002"
    assert store.get("D3", identity=PLANNER) is None


def test_missing_erp_mapping_fails_closed():
    store = DraftStore()
    identity = ControlledIdentity("unmapped", Role.PLANNER, {SCOPE})

    with pytest.raises(PermissionDenied):
        submit(store, identity=identity)


def test_cross_scope_operations_never_return_another_stores_draft():
    planner = ControlledIdentity("plan-a", Role.PLANNER, {SCOPE})
    other = ControlledIdentity("plan-b", Role.PLANNER, {"OTHER"})
    viewer = ControlledIdentity("view-a", Role.VIEWER, {SCOPE})
    registry = ErpRegistry({
        planner.identity_id: ErpAuthorization({SCOPE}),
        other.identity_id: ErpAuthorization({"OTHER"}),
        viewer.identity_id: ErpAuthorization({SCOPE}),
    })
    store = DraftStore(erp_registry=registry)
    created = submit(store, identity=planner).draft
    assert created is not None
    with pytest.raises(PermissionDenied):
        submit(store, identity=other, key="new", sku="SKU-NEW")
    with pytest.raises(PermissionDenied):
        submit(store, identity=other)
    with pytest.raises(PermissionDenied):
        submit(store, identity=other, key="new")
    with pytest.raises(PermissionDenied):
        submit(store, identity=other, scope="OTHER")

    assert store.get(created.draft_id, identity=other) is None
    assert store.count(identity=other) == 0
    assert store.get(created.draft_id, identity=viewer) == created
    assert store.count(identity=viewer) == 1
    with pytest.raises(PermissionDenied):
        store.get(created.draft_id)
    with pytest.raises(PermissionDenied):
        store.count()


@pytest.mark.parametrize(
    ("agent_grants", "erp_grants"),
    [({SCOPE}, {(SCOPE, "W1")}), ({(SCOPE, "W1")}, {SCOPE})],
)
def test_warehouse_draft_requires_exact_grant_from_both_sides(agent_grants, erp_grants):
    warehouse = (SCOPE, "W1")
    mixed = ControlledIdentity("mixed", Role.PLANNER, agent_grants)
    exact = ControlledIdentity("exact", Role.PLANNER, {warehouse})
    registry = ErpRegistry({
        mixed.identity_id: ErpAuthorization(erp_grants),
        exact.identity_id: ErpAuthorization({warehouse}),
    })
    store = DraftStore(erp_registry=registry)

    with pytest.raises(PermissionDenied):
        submit(store, identity=mixed, scope=warehouse)
    created = submit(store, identity=exact, scope=warehouse).draft
    assert created is not None
    assert store.get(created.draft_id, identity=mixed) is None
    assert store.count(identity=exact) == 1


def test_concurrent_same_key_writes_apply_scope_before_deduplication():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    allowed = ControlledIdentity("allowed", Role.PLANNER, {SCOPE})
    denied = ControlledIdentity("denied", Role.PLANNER, {"OTHER"})
    registry = ErpRegistry({
        allowed.identity_id: ErpAuthorization({SCOPE}),
        denied.identity_id: ErpAuthorization({"OTHER"}),
    })
    store = DraftStore(erp_registry=registry)
    barrier = Barrier(4)

    def attempt(identity):
        barrier.wait(timeout=5)
        try:
            return submit(store, identity=identity)
        except PermissionDenied:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        first, second, third, fourth = pool.map(attempt, (allowed, allowed, denied, denied))

    assert third is fourth is None
    assert {first.status, second.status} == {SubmitStatus.CREATED, SubmitStatus.EXISTING}
    assert first.draft == second.draft
    assert store.count(identity=allowed) == 1
    assert store.count(identity=denied) == 0
