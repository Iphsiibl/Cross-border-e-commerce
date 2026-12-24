"""T-307 测试用的受控身份、审批人池、模拟 ERP 与步进时钟。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from access.scope import ControlledIdentity, ErpAuthorization, ErpRegistry, Role
from supply.policy import ApprovalNode

PURCHASE_MANAGER = ApprovalNode.PURCHASE_MANAGER
FINANCE_REVIEW = ApprovalNode.FINANCE_REVIEW
OWNER = ApprovalNode.OWNER


def make_identity(
    identity_id: str,
    *,
    nodes: tuple[ApprovalNode, ...] = (),
    role: Role = Role.PLANNER,
) -> ControlledIdentity:
    """创建一个带指定审批节点授权的受控身份。"""
    return ControlledIdentity(
        identity_id=identity_id,
        role=role,
        stores=frozenset({"STORE-A"}),
        approver_nodes=frozenset(node.value for node in nodes),
    )


# 发起人与普通角色
PLANNER = make_identity("id-planner")
PLANNER_TWO = make_identity("id-planner-2")
VIEWER = make_identity("id-viewer", role=Role.VIEWER)

# 节点审批人
PM_ALICE = make_identity("pm-alice", nodes=(PURCHASE_MANAGER,), role=Role.BUYER)
PM_BOB = make_identity("pm-bob", nodes=(PURCHASE_MANAGER,), role=Role.BUYER)
FIN_CAROL = make_identity("fin-carol", nodes=(FINANCE_REVIEW,), role=Role.BUYER)
OWNER_DAVE = make_identity("owner-dave", nodes=(OWNER,))

# 本身持有审批节点授权的发起人（用于核验不得自审）
PM_INITIATOR = make_identity("pm-initiator", nodes=(PURCHASE_MANAGER,), role=Role.BUYER)
FIN_INITIATOR = make_identity("fin-initiator", nodes=(FINANCE_REVIEW,), role=Role.BUYER)


def execution_registry() -> ErpRegistry:
    return ErpRegistry({PLANNER.identity_id: ErpAuthorization({"STORE-A"}, {"erp_write"})})


def standard_pool() -> list[ControlledIdentity]:
    """标准审批人池：两名采购经理、一名财务、一名负责人。"""
    return [PM_ALICE, PM_BOB, FIN_CAROL, OWNER_DAVE]


def stepping_clock(
    start: datetime | None = None,
    step: timedelta = timedelta(seconds=1),
):
    """每次调用前进固定步长的 UTC 时钟，便于断言账本时间顺序。"""
    current = start or datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
    state = {"now": current}

    def now() -> datetime:
        value = state["now"]
        state["now"] = value + step
        return value

    return now


class SimulatedErp:
    """受控模拟 ERP：记录被调用的审批单，用于断言失败操作无 ERP 写入。"""

    def __init__(self) -> None:
        self.writes: list[object] = []

    def write(self, approval: object) -> str:
        self.writes.append(approval)
        return f"PO-2026-{len(self.writes):04d}"
