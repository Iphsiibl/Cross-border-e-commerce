"""受控身份与密钥绑定（FR-036、Q-013）。

身份只能由服务端或受控测试环境通过绑定表创建；请求体、CLI 参数等
自报的角色一律忽略。密钥缺失或未知即拒绝，没有提权或备用凭据路径。
"""

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import FrozenSet, Mapping, Optional


class PermissionDenied(Exception):
    """身份不明或越权时抛出。消息只描述原因，不携带密钥等敏感值。"""


StoreKey = str | tuple[str, str]


def freeze_grants(values, *, allow_pairs: bool = False) -> frozenset:
    """复制授权集合。店铺标识和精确店仓组合分别匹配，不展开通配权限。"""
    if not isinstance(values, (set, frozenset, list, tuple)):
        raise PermissionDenied("授权集合无效")
    snapshot = tuple(values)
    for value in snapshot:
        if isinstance(value, str) and value.strip():
            continue
        if (allow_pairs and isinstance(value, tuple) and len(value) == 2
                and all(isinstance(part, str) and part.strip() for part in value)):
            continue
        raise PermissionDenied("授权标识无效")
    return frozenset(snapshot)


class Role(Enum):
    """供应链业务角色（S-001 §12.2）。审批权不属于业务角色，按节点另行授权。"""

    PLANNER = "planner"
    BUYER = "buyer"
    VIEWER = "viewer"


@dataclass(frozen=True)
class ControlledIdentity:
    """受控身份：由服务端绑定的角色与店仓范围，构造后不可变。

    角色必须是 :class:`Role` 实例。非法角色说明身份不可信，按拒绝处理
    （FR-036：身份不明或越权抛 PermissionDenied），不暴露实现细节。
    """

    identity_id: str
    role: Role
    stores: FrozenSet[StoreKey] = frozenset()
    approver_nodes: FrozenSet[str] = field(default=frozenset())

    def __post_init__(self) -> None:
        require_identity(self)
        object.__setattr__(self, "stores", freeze_grants(self.stores, allow_pairs=True))
        object.__setattr__(self, "approver_nodes", freeze_grants(self.approver_nodes))
        if not isinstance(self.role, Role):
            raise PermissionDenied("角色非法，身份不可信，操作被拒绝")


def require_identity(identity: object) -> ControlledIdentity:
    """在受控身份创建和使用时拒绝空白标识，不改写有效标识。"""
    if not isinstance(identity, ControlledIdentity):
        raise PermissionDenied("身份不明，操作被拒绝")
    identity_id = getattr(identity, "identity_id", None)
    if not isinstance(identity_id, str) or not identity_id.strip():
        raise PermissionDenied("身份标识无效，操作被拒绝")
    return identity


class IdentityRegistry:
    """服务端持有的「呈现密钥 → 受控身份」绑定表。构造后只读。"""

    def __init__(self, bindings: Optional[Mapping[str, ControlledIdentity]] = None):
        snapshot = dict(bindings or {})
        for key, identity in snapshot.items():
            if not isinstance(key, str) or not key.strip():
                raise PermissionDenied("绑定凭据无效，操作被拒绝")
            require_identity(identity)
        self._bindings: Mapping[str, ControlledIdentity] = MappingProxyType(snapshot)

    def resolve(
        self,
        presented_key: Optional[str],
        *,
        claimed_role: object = None,
    ) -> ControlledIdentity:
        """按绑定表解析受控身份。

        claimed_role 是请求体或 CLI 参数自报的角色，一律忽略，不参与判定。
        凭据缺失或未绑定即抛 PermissionDenied，无重试或降级路径。
        """
        del claimed_role  # 自报角色不获得权限（Q-013）。
        if not isinstance(presented_key, str) or not presented_key.strip():
            raise PermissionDenied("身份不明或凭据缺失，操作被拒绝")
        identity = self._bindings.get(presented_key)
        if identity is None:
            raise PermissionDenied("凭据未绑定受控身份，操作被拒绝")
        return require_identity(identity)
