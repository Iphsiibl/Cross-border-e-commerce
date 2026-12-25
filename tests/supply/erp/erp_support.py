"""T-309 测试用受控身份、ERP 授权表、时钟、堆栈与并发辅助。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier

from access.scope import (
    ControlledIdentity,
    ErpAuthorization,
    ErpRegistry,
    Role,
)
from supply.dedup import SubmitStatus
from supply.erp import ErpPurchaseService, LocalSimulatedErp
from supply.orders import OrderService
from supply.policy import ApprovalNode

PURCHASE_MANAGER = ApprovalNode.PURCHASE_MANAGER
FINANCE_REVIEW = ApprovalNode.FINANCE_REVIEW
OWNER = ApprovalNode.OWNER

STORE_A = "STORE-A"
STORE_B = "STORE-B"
SCOPE = (STORE_A, "W1")
OTHER_SCOPE = (STORE_B, "W1")
OBSERVATION = date(2026, 9, 20)

SKU = "SKU-001"
SKU_HIGH = "SKU-HIGH"
SUPPLIER_B = "SUP-B"
SUPPLIER_C = "SUP-C"
SUPPLIER_X = "SUP-X"
QTY = 240
UNIT_PRICE = Decimal("20")


def make_identity(
    identity_id: str,
    *,
    role: Role = Role.PLANNER,
    stores: frozenset = frozenset({SCOPE}),
    nodes: tuple[ApprovalNode, ...] = (),
) -> ControlledIdentity:
    return ControlledIdentity(
        identity_id=identity_id,
        role=role,
        stores=stores,
        approver_nodes=frozenset(node.value for node in nodes),
    )


PLANNER = make_identity("planner-1")
PLANNER_TWO = make_identity("planner-2")
BUYER = make_identity("buyer-1", role=Role.BUYER)
VIEWER = make_identity("viewer-1", role=Role.VIEWER)
OUTSIDER = make_identity("planner-outside", stores=frozenset({OTHER_SCOPE}))
UNMAPPED = make_identity("unmapped-planner")

PM_ALICE = make_identity("pm-alice", role=Role.BUYER, nodes=(PURCHASE_MANAGER,))
PM_BOB = make_identity("pm-bob", role=Role.BUYER, nodes=(PURCHASE_MANAGER,))
FIN_CAROL = make_identity("fin-carol", role=Role.BUYER, nodes=(FINANCE_REVIEW,))
OWNER_DAVE = make_identity("owner-dave", nodes=(OWNER,))
PM_INITIATOR = make_identity(
    "pm-initiator", role=Role.BUYER, nodes=(PURCHASE_MANAGER,)
)

ALL_IDENTITIES = (
    PLANNER,
    PLANNER_TWO,
    BUYER,
    VIEWER,
    OUTSIDER,
    PM_ALICE,
    PM_BOB,
    FIN_CAROL,
    OWNER_DAVE,
    PM_INITIATOR,
)


def make_registry(*, extra: dict | None = None) -> ErpRegistry:
    """默认受控 ERP 授权表：每个身份与 Agent 同范围，可调用模拟写入接口。"""
    mapping: dict[str, ErpAuthorization] = {
        identity.identity_id: ErpAuthorization(
            identity.stores, {"erp_write"}
        )
        for identity in ALL_IDENTITIES
    }
    if extra:
        mapping.update(extra)
    return ErpRegistry(mapping)


def stepping_clock(
    start: datetime | None = None,
    step: timedelta = timedelta(seconds=1),
):
    current = start or datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
    state = {"now": current}

    def now() -> datetime:
        value = state["now"]
        state["now"] = value + step
        return value

    return now


def build_stack(
    *,
    clock=None,
    registry: ErpRegistry | None = None,
    master_suppliers: tuple[str, ...] = ("SUP-B", "SUP-C"),
):
    """组装已验收的 T-308 OrderService、本地模拟 ERP 与 T-309 执行服务。"""
    clock = clock or stepping_clock()
    registry = registry if registry is not None else make_registry()
    order_service = OrderService(erp_registry=registry, clock=clock)
    erp = LocalSimulatedErp(master_suppliers=master_suppliers, clock=clock)
    execution = ErpPurchaseService(order_service, erp)
    return order_service, execution, erp


def submit_draft(
    order_service: OrderService,
    *,
    key: str = "K1",
    qty: int = QTY,
    sku: str = SKU,
):
    result = order_service.submit_draft(
        PLANNER,
        idempotency_key=key,
        quantity=qty,
        sku=sku,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert result.status is SubmitStatus.CREATED, result
    assert result.draft is not None
    return result.draft


def create_po(
    order_service: OrderService,
    draft,
    *,
    supplier_id: str = SUPPLIER_B,
    unit_price: Decimal = UNIT_PRICE,
    draft_supplier_id: str | None = None,
    **overrides,
):
    if draft_supplier_id is None:
        draft_supplier_id = supplier_id
    kwargs = {
        "supplier_id": supplier_id,
        "unit_price": unit_price,
        "draft_supplier_id": draft_supplier_id,
    }
    kwargs.update(overrides)
    return order_service.create_po(draft, PLANNER, **kwargs)


def submit_and_approve(execution: ErpPurchaseService, po_id: str) -> None:
    execution.submit(po_id, PLANNER)
    execution.approve(po_id, PM_ALICE)


def make_approved_single_po(
    order_service: OrderService,
    execution: ErpPurchaseService,
    *,
    key: str = "K1",
    supplier_id: str = SUPPLIER_B,
):
    draft = submit_draft(order_service, key=key)
    po = create_po(order_service, draft, supplier_id=supplier_id)
    submit_and_approve(execution, po.po_id)
    return draft, po


def make_high_po(
    order_service: OrderService,
    execution: ErpPurchaseService,
    *,
    key: str = "K-HIGH",
    qty: int = 1,
    unit_price: Decimal = Decimal("500001"),
):
    draft = submit_draft(
        order_service, key=key, qty=qty, sku=SKU_HIGH
    )
    po = create_po(order_service, draft, unit_price=unit_price)
    return draft, po


def run_concurrently(actions):
    barrier = Barrier(len(actions))
    results: list[object] = [None] * len(actions)
    errors: list[BaseException | None] = [None] * len(actions)

    def worker(index: int) -> None:
        barrier.wait()
        try:
            results[index] = actions[index]()
        except BaseException as exc:  # noqa: BLE001 - 测试记录所有异常供断言
            errors[index] = exc

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        list(pool.map(worker, range(len(actions))))
    return results, errors
