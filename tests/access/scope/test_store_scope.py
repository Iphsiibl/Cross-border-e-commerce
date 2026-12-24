"""ACC-225：Agent 业务店仓范围与 ERP 授权取交集，先过滤店仓再计数、分页或汇总。

缺映射即停止并提示；ERP 明确拒绝的接口同样被拒绝，系统不以高权账号重试。
"""

from collections import namedtuple

import pytest

from src.access.scope import (
    ControlledIdentity,
    ErpAuthorization,
    ErpRegistry,
    MissingErpMapping,
    PermissionDenied,
    Role,
    effective_stores,
    filter_records,
    require_erp_interface,
)

from support import CountingErpRegistry, FakeErpClient

Record = namedtuple("Record", ["store", "metric", "amount"])

SALES_AND_INVENTORY = (
    Record("STORE-A", "sales_qty", 10),
    Record("STORE-A", "inventory_qty", 25),
    Record("STORE-B", "sales_qty", 7),
    Record("STORE-B", "inventory_qty", 30),
)


def make_identity(identity_id, stores):
    return ControlledIdentity(identity_id, Role.PLANNER, frozenset(stores))


def make_erp_registry(authorizations) -> ErpRegistry:
    return ErpRegistry(authorizations)


def read_scoped_data(registry, erp, key, records):
    """数据读取编排：解析身份 → ERP 映射 → 交集 → 先过滤再返回。"""
    identity = registry.resolve(key)
    authorization = erp.authorization_for(identity)
    return filter_records(records, effective_stores(identity, authorization))


class TestStoreScopeIntersection:
    def test_agent_stores_intersect_with_erp_grant(self):
        identity = make_identity("id-a", {"STORE-A"})
        authorization = ErpAuthorization(
            stores=frozenset({"STORE-A", "STORE-B"}),
            allowed_interfaces=frozenset({"sales", "inventory"}),
        )

        assert effective_stores(identity, authorization) == frozenset({"STORE-A"})

    def test_read_returns_only_intersected_store_data(self):
        """身份绑定店铺 A、ERP 授权店铺 A 与 B：读取只返回店铺 A 的销量与库存。"""
        from src.access.scope import IdentityRegistry

        identity_registry = IdentityRegistry(
            {"key-a": make_identity("id-a", {"STORE-A"})}
        )
        erp = make_erp_registry(
            {
                "id-a": ErpAuthorization(
                    stores=frozenset({"STORE-A", "STORE-B"}),
                    allowed_interfaces=frozenset({"sales", "inventory"}),
                )
            }
        )

        visible = read_scoped_data(
            identity_registry, erp, "key-a", SALES_AND_INVENTORY
        )

        assert all(record.store == "STORE-A" for record in visible)
        assert {record.metric for record in visible} == {"sales_qty", "inventory_qty"}

    def test_counts_and_totals_are_computed_after_filtering(self):
        """先过滤店仓范围，再计数或汇总：B 店数据不进入计数与合计。"""
        visible = filter_records(
            SALES_AND_INVENTORY, frozenset({"STORE-A"})
        )

        assert len(visible) == 2
        assert sum(record.amount for record in visible) == 35

    def test_empty_intersection_returns_no_records(self):
        identity = make_identity("id-x", {"STORE-X"})
        authorization = ErpAuthorization(
            stores=frozenset({"STORE-A", "STORE-B"}),
            allowed_interfaces=frozenset({"sales"}),
        )

        visible = filter_records(
            SALES_AND_INVENTORY, effective_stores(identity, authorization)
        )

        assert visible == ()

    def test_equal_scopes_keep_every_record(self):
        identity = make_identity("id-ab", {"STORE-A", "STORE-B"})
        authorization = ErpAuthorization(
            stores=frozenset({"STORE-A", "STORE-B"}),
            allowed_interfaces=frozenset({"sales"}),
        )

        visible = filter_records(
            SALES_AND_INVENTORY, effective_stores(identity, authorization)
        )

        assert len(visible) == len(SALES_AND_INVENTORY)

    def test_identity_without_store_binding_sees_nothing(self):
        identity = make_identity("id-empty", [])
        authorization = ErpAuthorization(
            stores=frozenset({"STORE-A"}),
            allowed_interfaces=frozenset({"sales"}),
        )

        assert effective_stores(identity, authorization) == frozenset()


class TestMissingErpMapping:
    def test_store_c_without_mapping_stops_with_hint(self):
        """绑定店铺 C 而 ERP 无映射：停止并提示缺少映射。"""
        registry = ErpRegistry({})
        identity = make_identity("id-c", {"STORE-C"})

        with pytest.raises(MissingErpMapping, match="缺少映射"):
            registry.authorization_for(identity)

    def test_missing_mapping_is_reported_as_permission_denied(self):
        """缺映射属于拒绝（停止），与规格输出的 PermissionDenied 同族。"""
        registry = ErpRegistry({})
        identity = make_identity("id-c", {"STORE-C"})

        with pytest.raises(PermissionDenied):
            registry.authorization_for(identity)

    def test_missing_mapping_does_not_fall_back_to_another_account(self):
        """缺映射即停止：不改用其他 ERP 账号的映射继续。"""
        erp = CountingErpRegistry(
            {
                "id-a": ErpAuthorization(
                    stores=frozenset({"STORE-A"}),
                    allowed_interfaces=frozenset({"sales"}),
                ),
            }
        )
        client = FakeErpClient(erp)

        with pytest.raises(MissingErpMapping):
            client.call(make_identity("id-c", {"STORE-C"}), "sales")

        assert client.attempts == [("id-c", "sales")]
        assert "id-a" not in erp.lookups


class TestErpInterfaceRestriction:
    def make_authorized(self):
        return ErpAuthorization(
            stores=frozenset({"STORE-A", "STORE-B"}),
            allowed_interfaces=frozenset({"sales", "inventory"}),
        )

    def test_allowed_interface_passes(self):
        require_erp_interface(self.make_authorized(), "sales")

    def test_rejected_aggregate_interface_is_denied(self):
        """ERP 对受限账号明确拒绝的汇总接口同样被拒绝。"""
        with pytest.raises(PermissionDenied):
            require_erp_interface(self.make_authorized(), "aggregate_sales_summary")

    def test_denied_interface_stops_without_switching_account(self):
        """拒绝即停止：不换更高权限 ERP 账号重试。

        客户端带有可回退的高权身份，实际尝试顺序记录在 attempts 中；若实现
        改为换账号重试，attempts 会出现第二个身份，断言即失败。
        """
        erp = CountingErpRegistry(
            {
                "id-restricted": ErpAuthorization(
                    stores=frozenset({"STORE-A"}),
                    allowed_interfaces=frozenset({"sales", "inventory"}),
                ),
                "id-admin": ErpAuthorization(
                    stores=frozenset({"STORE-A", "STORE-B"}),
                    allowed_interfaces=frozenset(
                        {"sales", "inventory", "aggregate_sales_summary"}
                    ),
                ),
            }
        )
        client = FakeErpClient(erp, fallbacks=[make_identity("id-admin", {"STORE-B"})])

        with pytest.raises(PermissionDenied):
            client.call(
                make_identity("id-restricted", {"STORE-A"}),
                "aggregate_sales_summary",
            )

        assert client.attempts == [("id-restricted", "aggregate_sales_summary")]
        assert "id-admin" not in erp.lookups

    def test_allowed_interface_reaches_the_erp_call(self):
        """对照：接口被允许时调用方正常返回并完成查询。"""
        erp = CountingErpRegistry(
            {
                "id-restricted": ErpAuthorization(
                    stores=frozenset({"STORE-A"}),
                    allowed_interfaces=frozenset({"sales", "inventory"}),
                ),
            }
        )
        client = FakeErpClient(erp)

        assert client.call(make_identity("id-restricted", {"STORE-A"}), "sales") == "ok"
        assert client.attempts == [("id-restricted", "sales")]


def test_warehouse_pairs_do_not_grant_cross_product_or_store_totals():
    Row = namedtuple("Row", "store warehouse amount")
    identity = make_identity("u", {("A", "W1"), ("B", "W2")})
    erp = ErpAuthorization(frozenset({("A", "W1"), ("A", "W2"), ("B", "W1")}))
    rows = [Row("A", "W1", 1), Row("A", "W2", 2), Row("B", "W1", 4),
            Row("B", "W2", 8), Record("A", "sales", 16)]
    visible = filter_records(rows, effective_stores(identity, erp))
    assert visible == (rows[0],)
    assert sum(r.amount for r in visible) == 1
    assert filter_records(rows[:4], {"A"}) == ()


def test_grants_are_snapshots_under_concurrent_mutation():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    grants = {"A"}
    identity = ControlledIdentity("u", Role.PLANNER, grants, grants)
    erp = ErpAuthorization(grants, grants)
    barrier = Barrier(5)

    def read_grants():
        barrier.wait()
        return identity.stores, identity.approver_nodes, erp.stores, erp.allowed_interfaces

    with ThreadPoolExecutor(4) as pool:
        reads = [pool.submit(read_grants) for _ in range(4)]
        barrier.wait()
        grants.add("B")
    for future in reads:
        assert future.result() == (frozenset({"A"}),) * 4
    assert effective_stores(identity, erp) == {"A"}


@pytest.mark.parametrize("bad", ["AB", {""}, {("A", " ")}, {123}])
def test_invalid_grants_denied(bad):
    with pytest.raises(PermissionDenied):
        ControlledIdentity("u", Role.PLANNER, bad)
    with pytest.raises(PermissionDenied):
        ErpAuthorization(bad)


@pytest.mark.parametrize("bad", [{" "}, {("A", "W1")}, "node"])
def test_non_store_grants_require_nonempty_string_members(bad):
    with pytest.raises(PermissionDenied):
        ControlledIdentity("u", Role.PLANNER, approver_nodes=bad)
    with pytest.raises(PermissionDenied):
        ErpAuthorization(allowed_interfaces=bad)


@pytest.mark.parametrize("agent, erp, expected", [
    ({"A"}, {("A", "W1")}, 0),
    ({("A", "W1")}, {"A"}, 0),
    ({"A"}, {"A"}, 0),
    ({("A", "W1")}, {("A", "W1")}, 1),
])
def test_acc235_warehouse_requires_both_explicit_grants(agent, erp, expected):
    Row = namedtuple("WarehouseRow", "store warehouse amount")
    rows = [Row("A", "W1", 12), Row("A", "W2", 30)]
    allowed = effective_stores(make_identity("u", agent), ErpAuthorization(frozenset(erp)))
    visible = filter_records(rows, allowed)
    assert len(visible) == expected
    assert sum(row.amount for row in visible) == 12 * expected


@pytest.mark.parametrize("alias", ["warehouse_id", "warehouse_code", "shipping_warehouse", "depot"])
def test_unadapted_warehouse_rows_never_become_store_summaries(alias):
    from types import SimpleNamespace

    row = SimpleNamespace(store="A", metric="inventory", amount=42, **{alias: "W1"})
    assert filter_records([row], {"A"}) == ()
    assert filter_records([row], {("A", "W1")}) == ()


def test_incomplete_or_ambiguous_detail_is_not_a_store_summary():
    from types import SimpleNamespace

    rows = [SimpleNamespace(store="A", amount=42),
            SimpleNamespace(store="A", warehouse=None, amount=42),
            SimpleNamespace(store="A", warehouse="W1", warehouse_id="W2", amount=42)]
    assert filter_records(rows, {"A", ("A", "W1")}) == ()
    assert filter_records([Record("A", "sales", 3)], {"A"}) == (Record("A", "sales", 3),)


def test_simulated_erp_stops_after_authorized_call_with_admin_available():
    grant = ErpAuthorization(frozenset({"A"}), frozenset({"sales"}))
    erp = CountingErpRegistry({"limited": grant, "admin": grant})
    client = FakeErpClient(erp, fallbacks=[make_identity("admin", {"A"})])
    assert client.call(make_identity("limited", {"A"}), "sales") == "ok"
    assert client.attempts == [("limited", "sales")]
    assert erp.lookups == ["limited"]
