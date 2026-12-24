"""T-308 测试用的受控身份、ERP 授权表、时钟与模拟 ERP。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from access.scope import (
    ControlledIdentity,
    ErpAuthorization,
    ErpRegistry,
    Role,
)
from supply.approval import ControlPlane
from supply.policy import ApprovalNode

PURCHASE_MANAGER = ApprovalNode.PURCHASE_MANAGER
FINANCE_REVIEW = ApprovalNode.FINANCE_REVIEW
OWNER = ApprovalNode.OWNER

STORE_A = "STORE-A"
STORE_B = "STORE-B"
SCOPE = (STORE_A, "W1")
OTHER_SCOPE = (STORE_B, "W1")

SKU = "SKU-001"
SUPPLIER_B = "SUP-B"
SUPPLIER_C = "SUP-C"
QTY = 240
UNIT_PRICE = "20"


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


def make_registry(*, extra: dict | None = None) -> ErpRegistry:
    """默认受控 ERP 授权表：每个身份与 Agent 同范围，可调用模拟写入接口。"""
    identities = (
        PLANNER,
        PLANNER_TWO,
        BUYER,
        VIEWER,
        OUTSIDER,
        PM_ALICE,
        PM_BOB,
        FIN_CAROL,
        OWNER_DAVE,
    )
    mapping: dict[str, ErpAuthorization] = {
        identity.identity_id: ErpAuthorization(
            identity.stores, {"erp_write"}
        )
        for identity in identities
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


def standard_pool() -> list[ControlledIdentity]:
    return [PM_ALICE, PM_BOB, FIN_CAROL, OWNER_DAVE]


class SimulatedErp:
    """受控模拟 ERP：记录写入调用，用于断言未批准前写入为零。"""

    def __init__(self) -> None:
        self.writes: list[object] = []

    def write(self, approval: object) -> str:
        self.writes.append(approval)
        return f"PO-2026-{len(self.writes):04d}"


def make_control(registry: ErpRegistry | None = None, *, clock=None) -> ControlPlane:
    registry = registry if registry is not None else make_registry()
    return ControlPlane(erp_registry=registry, clock=clock or stepping_clock())
