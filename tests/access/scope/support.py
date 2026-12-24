"""T-301 共享测试替身：受保护操作编排、写状态账本与调用计数。

替身只做观测，不替代被测逻辑：写状态在授权通过后才记录，调用计数记录
真实的绑定表与 ERP 授权表查询，使「无副作用」「不换账号重试」「每次重新
校验」这类断言可以证伪，而不是恒真。
"""

from typing import Any, List, Mapping, Optional, Sequence, Tuple

from src.access.scope import (
    Action,
    ControlledIdentity,
    ErpAuthorization,
    ErpRegistry,
    IdentityRegistry,
    authorize,
    require_erp_interface,
)


class FakeWriteState:
    """模拟受保护写状态的账本：PO、审批、ERP 记录分开登记。

    三类记录各有独立入口：授权通过才会写入，因此「无记录」断言可被证伪。
    """

    def __init__(self) -> None:
        self.po_records: List[str] = []
        self.approval_records: List[str] = []
        self.erp_records: List[str] = []

    def record_po(self) -> None:
        self.po_records.append("po-draft")

    def record_approval(self) -> None:
        self.approval_records.append("approval")

    def record_erp(self) -> None:
        self.erp_records.append("erp-write")

    def no_records(self) -> bool:
        return not (self.po_records or self.approval_records or self.erp_records)


def initiate(
    registry: IdentityRegistry,
    state: FakeWriteState,
    key: Optional[str],
    action: Action,
    *,
    claimed_role: object = None,
    target: str = "po",
    **kwargs: Any,
) -> ControlledIdentity:
    """受保护操作的编排次序：解析身份 → 授权 → 写状态。

    解析或授权抛 PermissionDenied 时，写状态不会执行。``claimed_role`` 是请求体
    或 CLI 自报角色，交由绑定表处理；``target`` 指明授权通过后写入哪类记录。
    """
    identity = registry.resolve(key, claimed_role=claimed_role)
    authorize(identity, action, **kwargs)
    if target == "po":
        state.record_po()
    elif target == "approval":
        state.record_approval()
    elif target == "erp":
        state.record_erp()
    else:
        raise ValueError(f"未知写入目标：{target}")
    return identity


class CountingIdentityRegistry(IdentityRegistry):
    """记录绑定表查询次数与被查询的密钥。

    ``lookups`` 直接反映实现是否在拒绝后改用其他密钥重试或提权。
    """

    def __init__(self, bindings: Optional[Mapping[str, ControlledIdentity]] = None) -> None:
        super().__init__(bindings)
        self.lookups: List[Any] = []

    def resolve(
        self,
        presented_key: Optional[str],
        *,
        claimed_role: object = None,
    ) -> ControlledIdentity:
        self.lookups.append(presented_key)
        return super().resolve(presented_key, claimed_role=claimed_role)


class CountingErpRegistry(ErpRegistry):
    """记录 ERP 授权表按哪个身份被查询。

    ``lookups`` 直接反映缺映射或接口拒绝后是否回退到其他 ERP 账号。
    """

    def __init__(self, authorizations: Mapping[str, ErpAuthorization]) -> None:
        super().__init__(authorizations)
        self.lookups: List[Any] = []

    def authorization_for(self, identity: ControlledIdentity) -> ErpAuthorization:
        self.lookups.append(getattr(identity, "identity_id", None))
        return super().authorization_for(identity)


class FakeErpClient:
    """模拟 ERP 调用方：接口被拒即停止，不换更高权限账号重试。

    ``fallbacks`` 是「若允许换账号则可用」的高权身份。``attempts`` 按实际尝试
    顺序记录，因此「是否换账号重试」是可断言的，而不是靠反复调用同一纯函数。
    """

    def __init__(
        self,
        registry: ErpRegistry,
        fallbacks: Sequence[ControlledIdentity] = (),
    ) -> None:
        self.registry = registry
        self.fallbacks = list(fallbacks)
        self.attempts: List[Tuple[str, str]] = []

    def call(self, identity: ControlledIdentity, interface: str) -> str:
        self.attempts.append((identity.identity_id, interface))
        authorization = self.registry.authorization_for(identity)
        require_erp_interface(authorization, interface)
        return "ok"
