"""T-305 补货计算测试夹具：V1.0 标准算例与常用请求构造。

依据：specs/assets/FR-019.yaml、FR-021.yaml、FR-023.yaml、
specs/index.yaml T-305、Q-025、Q-037、Q-038、Q-039、Q-042（D-005）。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from access.scope import ControlledIdentity, ErpAuthorization, ErpRegistry, Role
from supply.dedup import DraftStore
from supply.replenish import (
    ERP_SUMMARY_INTERFACE,
    INVENTORY_SCOPE_V1,
    ErpReference,
    InventorySnapshot,
    ReplenishRule,
    ReplenishmentRequest,
    ReplenishmentResult,
    SalesDay,
    SalesWindow,
)
from supply.route import ROUTE_POLICY_VERSION, ApprovalRoute
from supply.stops import SupplierCandidate
from supply.transit import Shipment

PLANNER = ControlledIdentity(
    identity_id="planner-1",
    role=Role.PLANNER,
    stores={"store-A", "store-B"},
)
BUYER = ControlledIdentity(
    identity_id="buyer-1",
    role=Role.BUYER,
    stores={"store-A", "store-B"},
)
VIEWER = ControlledIdentity(
    identity_id="viewer-1",
    role=Role.VIEWER,
    stores={"store-A", "store-B"},
)

SKU = "store-A_T恤_白_M"
SCOPE = "store-A"
AS_OF = date(2026, 9, 16)
IDEMPOTENCY_KEY = "demo-1"
UNIT = "件"
TARGET_DATE = date(2026, 9, 26)
VALID_SUPPLIERS = (SupplierCandidate(supplier_id="SUP-A", compliance="ok"),)


def standard_windows() -> tuple[SalesWindow, ...]:
    """V1.0 标准算例：90、60 天不完整，30/14/7/3 天完整无促销。"""
    return (
        SalesWindow(90, complete=False),
        SalesWindow(60, complete=False),
        SalesWindow(30, qty_sold=630, qty_cancelled=30, is_promo=False),
        SalesWindow(14, qty_sold=294, qty_cancelled=14, is_promo=False),
        SalesWindow(7, qty_sold=147, qty_cancelled=7, is_promo=False),
        SalesWindow(3, qty_sold=63, qty_cancelled=3, is_promo=False),
    )


def standard_inventory(**overrides: object) -> InventorySnapshot:
    values: dict[str, object] = {
        "sc_quantity_local_valid": 30,
        "product_valid_num": 30,
        "balances_available": 30,
        "fba": 20,
        "reserved": 8,
        "unavailable": 5,
        "pending_transfer": 10,
        "pending_inspection": 12,
        "snapshot_at": date(2026, 9, 15),
    }
    values.update(overrides)
    return InventorySnapshot(**values)


def standard_rule(**overrides: object) -> ReplenishRule:
    values: dict[str, object] = {
        "lead_time_days": 10,
        "safety_days": 5,
        "moq": 50,
        "carton": 12,
        "unit_cost": Decimal("20"),
        "budget": Decimal("10000"),
    }
    values.update(overrides)
    return ReplenishRule(**values)


def standard_shipments() -> tuple[Shipment, ...]:
    """ACC-232 V1.0 标准货件：有效在途 12 + 8 = 20。"""
    return (
        Shipment("S1", SKU, SCOPE, 12, date(2026, 9, 24), True),
        Shipment("S2", SKU, SCOPE, 8, date(2026, 9, 26), True),
        Shipment("S3", SKU, SCOPE, 30, date(2026, 9, 27), True),
        Shipment("S4", SKU, SCOPE, 15, date(2026, 9, 23), False),
        Shipment("S1", SKU, SCOPE, 12, date(2026, 9, 24), True),
    )


def standard_erp_registry() -> ErpRegistry:
    """为测试身份提供可读取 ERP 汇总接口的受控授权映射（Q-038）。"""
    authorization = ErpAuthorization(
        stores={SCOPE, "store-B"},
        allowed_interfaces={ERP_SUMMARY_INTERFACE},
    )
    return ErpRegistry({
        PLANNER.identity_id: authorization,
        BUYER.identity_id: authorization,
        VIEWER.identity_id: authorization,
    })


def aligned_reference(**overrides: object) -> ErpReference:
    """与 V1.0 标准算例同口径的 ERP 对照数据。"""
    values: dict[str, object] = {
        "store": SCOPE,
        "sku": SKU,
        "observation_date": AS_OF,
        "inventory_scope": INVENTORY_SCOPE_V1,
        "unit": UNIT,
        "quantity_sug_purchase": 240,
        "window_days": 30,
    }
    values.update(overrides)
    return ErpReference(**values)


def make_request(**overrides: object) -> ReplenishmentRequest:
    values: dict[str, object] = {
        "identity": PLANNER,
        "sku": SKU,
        "scope": SCOPE,
        "as_of": AS_OF,
        "idempotency_key": IDEMPOTENCY_KEY,
        "unit": UNIT,
        "sales_windows": standard_windows(),
        "inventory": standard_inventory(),
        "shipments": standard_shipments(),
        "rule": standard_rule(),
        "candidate_suppliers": VALID_SUPPLIERS,
        "existing_draft": None,
        "erp_reference": None,
        "erp_registry": standard_erp_registry(),
    }
    values.update(overrides)
    return ReplenishmentRequest(**values)


def assert_standard_calculation(result: ReplenishmentResult) -> None:
    """核对 ACC-011 的全部标准中间值与结果。"""
    assert result.status.value == "ok"
    assert result.stopped is False
    assert result.stop_reason is None
    assert result.other_reasons == ()
    calculation = result.calculation
    assert calculation is not None
    assert calculation.window_days == 30
    assert calculation.window_start == date(2026, 8, 17)
    assert calculation.window_end == date(2026, 9, 15)
    assert calculation.net_sales_qty == 600
    assert calculation.daily_avg == 20
    assert calculation.target_date == TARGET_DATE
    assert calculation.target_stock == 300
    assert calculation.on_hand == 30
    assert calculation.fba == 20
    assert calculation.effective_transit == 20
    assert calculation.net_gap == 230
    assert calculation.moq == 50
    assert calculation.carton == 12
    assert calculation.suggested_qty == 240
    assert calculation.unit_cost == Decimal("20")
    assert calculation.cargo_value_cny == Decimal("4800")
    assert result.approval_route is ApprovalRoute.AUTO
    assert result.approval_policy_version == ROUTE_POLICY_VERSION
    assert result.purchase_execution_granted is False
    assert result.draft_created is False
    assert result.erp_writes == 0
    assert result.model_calls == 0


# ---------------------------------------------------------------------------
# 常用窗口夹具
# ---------------------------------------------------------------------------


def daily_window(
    window_days: int,
    *,
    start: date,
    rows: list[tuple[int, int, bool | None]],
) -> SalesWindow:
    """按连续日期构造带日明细的销量窗口。rows 为 (销量, 取消, 促销标记)。"""
    days = tuple(
        SalesDay(
            day=date.fromordinal(start.toordinal() + index),
            qty_sold=sold,
            qty_cancelled=cancelled,
            is_promo=promo,
        )
        for index, (sold, cancelled, promo) in enumerate(rows)
    )
    return SalesWindow(window_days, days=days)


def window_days_of(result: ReplenishmentResult) -> int:
    assert result.calculation is not None
    return result.calculation.window_days


def new_draft_store() -> DraftStore:
    registry = ErpRegistry({
        PLANNER.identity_id: ErpAuthorization({SCOPE, "store-B"}),
        BUYER.identity_id: ErpAuthorization({SCOPE, "store-B"}),
        VIEWER.identity_id: ErpAuthorization({SCOPE, "store-B"}),
    })
    return DraftStore(erp_registry=registry)


__all__ = [
    "AS_OF",
    "BUYER",
    "IDEMPOTENCY_KEY",
    "INVENTORY_SCOPE_V1",
    "PLANNER",
    "SCOPE",
    "SKU",
    "TARGET_DATE",
    "UNIT",
    "VALID_SUPPLIERS",
    "VIEWER",
    "aligned_reference",
    "assert_standard_calculation",
    "daily_window",
    "make_request",
    "new_draft_store",
    "standard_erp_registry",
    "standard_inventory",
    "standard_rule",
    "standard_shipments",
    "standard_windows",
    "window_days_of",
]
