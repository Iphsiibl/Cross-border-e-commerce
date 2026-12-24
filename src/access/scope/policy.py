"""角色 × 操作的授权矩阵（FR-036、C-09）。

读权限口径（需求负责人 2026-12-24 确认；不是规格原文，规格只给了能力上限）：
FR-036 与 §12.2 的「planner：run；buyer：仅 run；viewer：只读」三行是各角色的
能力上限，不是逐项白名单。读取低于 planner 的上限，是「能运行的角色」的基线
能力：planner 与 buyer 可读可运行，viewer 的上限是只读；读取范围受店仓交集
限制（Q-038）。因此 planner 与 buyer 当前在授权上完全相同，恢复供应链
（resume）的权限尚未实现，随 FR-035 批次另行评审。

审批按节点授权，与业务角色正交：业务角色不自动获得审批权（Q-014），持有节点
授权的身份才可审批该节点，节点之间不互通。

每次受保护操作都调用本模块重新校验，不缓存判定结果。身份不明、非法角色、
非法操作一律抛 PermissionDenied，不暴露 KeyError 等实现细节。
"""

from enum import Enum
from typing import FrozenSet, Mapping, Optional

from .identity import ControlledIdentity, PermissionDenied, Role, require_identity


class Action(Enum):
    """受保护操作类别。RUN 覆盖发起 PO 创建、发起 ERP 写入等受保护执行。"""

    READ = "read"
    RUN = "run"
    APPROVE = "approve"


_ROLE_ACTIONS: Mapping[Role, FrozenSet[Action]] = {
    Role.PLANNER: frozenset({Action.READ, Action.RUN}),
    Role.BUYER: frozenset({Action.READ, Action.RUN}),
    Role.VIEWER: frozenset({Action.READ}),
}


def authorize(
    identity: Optional[ControlledIdentity],
    action: Action,
    *,
    approval_node: Optional[str] = None,
) -> None:
    """允许则静默返回；身份不明或越权抛 PermissionDenied。

    READ / RUN 按角色矩阵判定；APPROVE 不按业务角色判定，身份必须
    持有该节点的显式授权，节点之间不互通。身份、角色或操作类别非法时
    同样按拒绝处理。
    """
    identity = require_identity(identity)
    if not isinstance(action, Action):
        raise PermissionDenied("操作类别非法，操作被拒绝")
    if not isinstance(identity.role, Role):
        raise PermissionDenied("角色非法，操作被拒绝")
    if action is Action.APPROVE:
        if approval_node is None or approval_node not in identity.approver_nodes:
            raise PermissionDenied("该身份未获此审批节点授权，操作被拒绝")
        return
    allowed = _ROLE_ACTIONS.get(identity.role)
    if allowed is None or action not in allowed:
        raise PermissionDenied(
            f"角色 {identity.role.value} 无 {action.value} 权限，操作被拒绝"
        )
