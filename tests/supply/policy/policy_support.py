"""T-306 测试用的受控身份与审批人池。

审批权按节点授权，与业务角色正交（Q-014、FR-036）。身份使用 T-301 已验收的
``access.scope.ControlledIdentity``，节点授权写进 ``approver_nodes``。
"""

from __future__ import annotations

from access.scope import ControlledIdentity, Role
from supply.policy import ApprovalNode


def make_identity(
    identity_id: str,
    *,
    nodes: tuple[str, ...] = (),
    role: Role = Role.PLANNER,
) -> ControlledIdentity:
    """创建一个带指定审批节点授权的受控身份。"""
    return ControlledIdentity(
        identity_id=identity_id,
        role=role,
        stores=frozenset({"STORE-A"}),
        approver_nodes=frozenset(nodes),
    )


PURCHASE_MANAGER = ApprovalNode.PURCHASE_MANAGER.value
FINANCE_REVIEW = ApprovalNode.FINANCE_REVIEW.value
OWNER = ApprovalNode.OWNER.value


def standard_pool() -> list[ControlledIdentity]:
    """标准审批人池：两名采购经理、一名财务、一名负责人。"""
    return [
        make_identity("pm-alice", nodes=(PURCHASE_MANAGER,)),
        make_identity("pm-bob", nodes=(PURCHASE_MANAGER,), role=Role.BUYER),
        make_identity("fin-carol", nodes=(FINANCE_REVIEW,), role=Role.BUYER),
        make_identity("owner-dave", nodes=(OWNER,)),
    ]


def planner_initiator() -> ControlledIdentity:
    """没有审批节点授权的普通计划员发起人。"""
    return make_identity("id-planner")
