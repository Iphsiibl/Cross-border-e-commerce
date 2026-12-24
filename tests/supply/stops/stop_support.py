"""T-303 停止条件测试夹具：构造合法基线及六类异常输入。

依据：specs/assets/FR-020.yaml、specs/index.yaml T-303、
S-001 §8.2.2 FR-020、§9.2.3 停止条件规则、Q-024、Q-025。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from access.scope import ControlledIdentity, ErpAuthorization, ErpRegistry, Role
from supply.dedup import Draft, DraftStore
from supply.stops import StopCheckInput, SupplierCandidate

PLANNER = ControlledIdentity(
    identity_id="planner-1",
    role=Role.PLANNER,
    stores={"US-FC", "EU-FC"},
)
SKU = "SKU-001"
SCOPE = "US-FC"
OBSERVATION = date(2026, 9, 16)
IDEMPOTENCY_KEY = "K1"

VALID_SALES_WINDOWS = ({"window_days": 30, "net_sales_qty": 600},)
VALID_SUPPLIERS = (SupplierCandidate(supplier_id="SUP-A", compliance="ok"),)


def new_draft_store() -> DraftStore:
    """创建只含本任务测试身份的草稿存储（T-302 真实实现，只读配合使用）。"""
    registry = ErpRegistry({
        PLANNER.identity_id: ErpAuthorization({SCOPE, "EU-FC"}),
    })
    return DraftStore(erp_registry=registry)


def create_existing_draft(
    store: DraftStore,
    *,
    quantity: int = 240,
    key: str = IDEMPOTENCY_KEY,
    sku: str = SKU,
    observation_date: date = OBSERVATION,
    scope: str = SCOPE,
) -> Draft:
    """通过 T-302 创建一份真实草稿，模拟“同幂等键已存在草稿”。"""
    result = store.submit(
        PLANNER,
        idempotency_key=key,
        quantity=quantity,
        sku=sku,
        observation_date=observation_date,
        scope=scope,
    )
    assert result.draft is not None
    return result.draft


def valid_stop_input(**overrides: object) -> StopCheckInput:
    """返回一份全部校验可通过的输入，再按用例覆盖单个字段。"""
    values: dict[str, object] = {
        "sales_windows": VALID_SALES_WINDOWS,
        "on_hand": 30,
        "fba": 20,
        "carton": 12,
        "cargo_value_cny": Decimal("4800"),
        "budget_cny": Decimal("10000"),
        "suggested_qty": 240,
        "idempotency_key": IDEMPOTENCY_KEY,
        "existing_draft": None,
        "sku": SKU,
        "observation_date": OBSERVATION,
        "scope": SCOPE,
        "candidate_suppliers": VALID_SUPPLIERS,
    }
    values.update(overrides)
    return StopCheckInput(**values)


def missing_sales_input() -> StopCheckInput:
    """销量窗口缺失：其余字段合法，计算前无法得到销量。"""
    return valid_stop_input(sales_windows=None, suggested_qty=None)


def negative_inventory_input() -> StopCheckInput:
    """库存为负：on_hand=-1，计算前即停止。"""
    return valid_stop_input(on_hand=-1, suggested_qty=None)


def invalid_carton_input() -> StopCheckInput:
    """箱规为 0：取整前停止。"""
    return valid_stop_input(carton=0, suggested_qty=None)


def budget_conflict_input() -> StopCheckInput:
    """货值 600000 CNY 超预算 500000 CNY，计算后停止且不减量。"""
    return valid_stop_input(
        cargo_value_cny=Decimal("600000"),
        budget_cny=Decimal("500000"),
        suggested_qty=240,
    )


def idempotency_conflict_input(existing_draft: Draft) -> StopCheckInput:
    """同一幂等键已有数量 240 草稿，本次建议量 230。"""
    return valid_stop_input(
        suggested_qty=230,
        existing_draft=existing_draft,
        cargo_value_cny=Decimal("4600"),
    )


def no_compliant_supplier_input() -> StopCheckInput:
    """候选供应商 compliance 均不为 ok。"""
    return valid_stop_input(
        candidate_suppliers=(
            SupplierCandidate(supplier_id="SUP-A", compliance="pending"),
            SupplierCandidate(supplier_id="SUP-B", compliance="blocked"),
        ),
        suggested_qty=240,
    )
