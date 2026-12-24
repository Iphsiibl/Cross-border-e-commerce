"""T-305 ACC-228：本地库存来源去重、共享池父子行与冲突/未分配停止。

依据：specs/assets/FR-019.yaml、Q-025、Q-042（D-005）、ACC-228。
"""

from __future__ import annotations

import pytest

from replenish_support import (
    SKU,
    make_request,
    standard_inventory,
    standard_rule,
)
from supply.replenish import (
    NODE_ASIN,
    NODE_CHILD,
    NODE_INDEPENDENT,
    NODE_PARENT,
    InventorySnapshot,
    ReplenishmentStatus,
    SharedInventoryNode,
    calculate_replenishment,
)
from supply.stops import StopReason


def _local_snapshot(**overrides: object) -> InventorySnapshot:
    values: dict[str, object] = {
        "product_valid_num": None,
        "balances_available": None,
        "reserved": None,
        "unavailable": None,
        "pending_transfer": None,
        "pending_inspection": None,
    }
    values.update(overrides)
    return InventorySnapshot(**values)


# ---------------------------------------------------------------------------
# 本地三来源一致只计一次
# ---------------------------------------------------------------------------


def test_acc228_three_local_sources_agreeing_on_30_count_once_spot_stock_50():
    result = calculate_replenishment(make_request(inventory=standard_inventory()))

    assert result.status is ReplenishmentStatus.OK
    assert result.inventory is not None
    assert result.inventory.on_hand == 30
    assert result.inventory.fba == 20
    assert result.calculation is not None
    assert result.calculation.on_hand == 30
    assert result.calculation.fba == 20
    assert result.calculation.on_hand + result.calculation.fba == 50
    assert result.calculation.net_gap == 230


def test_local_priority_uses_primary_source_when_only_one_provided():
    inventory = _local_snapshot(sc_quantity_local_valid=30, fba=20)
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.OK
    assert result.calculation is not None
    assert result.calculation.on_hand == 30


@pytest.mark.parametrize(
    "overrides",
    [
        {"sc_quantity_local_valid": 30, "product_valid_num": 31},
        {"sc_quantity_local_valid": 30, "balances_available": 31},
        {"product_valid_num": 30, "balances_available": 31},
    ],
)
def test_acc228_unexplainable_local_source_conflict_stops(overrides):
    inventory = _local_snapshot(fba=20, **overrides)
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.calculation is None
    assert result.draft_created is False
    assert result.message is not None
    assert "冲突" in result.message
    assert "negative_inventory" in result.message


@pytest.mark.parametrize(
    "bad_local",
    [-1, -30, True, 1.5, "30", None],
)
def test_invalid_single_local_source_stops_negative_inventory(bad_local):
    inventory = _local_snapshot(sc_quantity_local_valid=bad_local, fba=20)
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.calculation is None
    assert result.message is not None
    assert "negative_inventory" in result.message


# ---------------------------------------------------------------------------
# 共享池父子行与节点类型
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("container_type", [NODE_PARENT, NODE_ASIN])
def test_acc228_shared_pool_parent_and_child_rows_are_not_double_counted(
    container_type,
):
    inventory = _local_snapshot(
        fba=20,
        shared_nodes=(
            SharedInventoryNode("P1", container_type, qty=30),
            SharedInventoryNode("P1", NODE_CHILD, qty=12, sku=SKU),
            SharedInventoryNode("P1", NODE_CHILD, qty=18, sku="OTHER-SKU"),
        ),
    )
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.OK
    assert result.inventory is not None
    assert result.inventory.on_hand == 12
    assert result.calculation is not None
    assert result.calculation.on_hand == 12
    assert result.calculation.net_gap == 248
    assert result.calculation.suggested_qty == 252


def test_shared_pool_independent_node_counts_once():
    inventory = _local_snapshot(
        fba=20,
        shared_nodes=(
            SharedInventoryNode("P1", NODE_INDEPENDENT, qty=30, sku="OTHER-SKU"),
            SharedInventoryNode("P2", NODE_INDEPENDENT, qty=7, sku=SKU),
        ),
    )
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.OK
    assert result.calculation is not None
    assert result.calculation.on_hand == 7


@pytest.mark.parametrize(
    "nodes",
    [
        (SharedInventoryNode("P1", NODE_PARENT, qty=30),),
        (SharedInventoryNode("P1", NODE_ASIN, qty=30),),
    ],
)
def test_acc228_unallocated_shared_pool_stops(nodes):
    inventory = _local_snapshot(fba=20, shared_nodes=nodes)
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.calculation is None
    assert result.draft_created is False
    assert result.message is not None
    assert "未分配" in result.message or "缺分配依据" in result.message


def test_acc228_partial_shared_allocation_stops_unallocated():
    inventory = _local_snapshot(
        fba=20,
        shared_nodes=(
            SharedInventoryNode("P1", NODE_PARENT, qty=30),
            SharedInventoryNode("P1", NODE_CHILD, qty=12, sku=SKU),
        ),
    )
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.message is not None
    assert "未分配" in result.message


def test_acc228_shared_child_quantity_conflict_stops():
    inventory = _local_snapshot(
        fba=20,
        shared_nodes=(
            SharedInventoryNode("P1", NODE_PARENT, qty=30),
            SharedInventoryNode("P1", NODE_CHILD, qty=12, sku=SKU),
            SharedInventoryNode("P1", NODE_CHILD, qty=19, sku="OTHER-SKU"),
        ),
    )
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.message is not None
    assert "冲突" in result.message


def test_acc228_local_source_and_shared_pool_mismatch_stops_conflict():
    inventory = InventorySnapshot(
        sc_quantity_local_valid=30,
        fba=20,
        shared_nodes=(
            SharedInventoryNode("P1", NODE_PARENT, qty=29),
            SharedInventoryNode("P1", NODE_CHILD, qty=29, sku=SKU),
        ),
    )
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.message is not None
    assert "冲突" in result.message


def test_acc228_local_source_and_matching_shared_pool_are_not_double_counted():
    inventory = InventorySnapshot(
        sc_quantity_local_valid=30,
        fba=20,
        shared_nodes=(
            SharedInventoryNode("P1", NODE_PARENT, qty=30),
            SharedInventoryNode("P1", NODE_CHILD, qty=30, sku=SKU),
        ),
    )
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.OK
    assert result.calculation is not None
    assert result.calculation.on_hand == 30
    assert result.calculation.net_gap == 230


@pytest.mark.parametrize(
    "bad_child",
    [
        pytest.param(
            SharedInventoryNode("P1", NODE_CHILD, qty=12, sku=None),
            id="missing-sku",
        ),
        pytest.param(
            SharedInventoryNode("P1", NODE_CHILD, qty=-1, sku=SKU),
            id="negative-qty",
        ),
        pytest.param(
            SharedInventoryNode("P1", NODE_CHILD, qty=None, sku=SKU),
            id="missing-qty",
        ),
    ],
)
def test_shared_child_without_sku_or_qty_stops_invalid(bad_child):
    inventory = _local_snapshot(
        fba=20,
        shared_nodes=(
            SharedInventoryNode("P1", NODE_PARENT, qty=30),
            bad_child,
        ),
    )
    result = calculate_replenishment(make_request(inventory=inventory))
    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.calculation is None


def test_mixed_independent_and_container_nodes_in_same_pool_stops_unclear():
    inventory = _local_snapshot(
        fba=20,
        shared_nodes=(
            SharedInventoryNode("P1", NODE_PARENT, qty=30),
            SharedInventoryNode("P1", NODE_CHILD, qty=30, sku=SKU),
            SharedInventoryNode("P1", NODE_INDEPENDENT, qty=5, sku=SKU),
        ),
    )
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.message is not None
    assert "不明" in result.message or "冲突" in result.message


# ---------------------------------------------------------------------------
# 物理总量扣减关系不明
# ---------------------------------------------------------------------------


def test_acc228_physical_total_without_clear_deductions_stops():
    inventory = _local_snapshot(
        fba=20,
        physical_total=50,
        reserved=8,
        unavailable=5,
    )
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.calculation is None
    assert result.draft_created is False
    assert result.message is not None
    assert "物理总量" in result.message or "扣减关系" in result.message


def test_no_inventory_source_at_all_stops_negative_inventory():
    inventory = _local_snapshot(fba=20)
    result = calculate_replenishment(make_request(inventory=inventory))

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.calculation is None
    assert result.message is not None


@pytest.mark.parametrize("bad_fba", [None, -1, True, 1.5, "20"])
def test_missing_or_invalid_fba_stops_negative_inventory(bad_fba):
    result = calculate_replenishment(
        make_request(inventory=_local_snapshot(sc_quantity_local_valid=30, fba=bad_fba))
    )

    assert result.status is ReplenishmentStatus.STOPPED
    assert result.stop_reason is StopReason.NEGATIVE_INVENTORY
    assert result.message is not None
    assert "negative_inventory" in result.message


def test_multiple_pre_calculation_stops_follow_fixed_order():
    """销量缺失 + 库存缺失同时命中：missing_sales 为主因，negative_inventory 列其余。"""
    inventory = _local_snapshot(fba=20)
    result = calculate_replenishment(
        make_request(sales_windows=None, inventory=inventory)
    )

    assert result.stop_reason is StopReason.MISSING_SALES
    assert result.other_reasons == (StopReason.NEGATIVE_INVENTORY,)
