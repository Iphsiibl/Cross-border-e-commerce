"""Agent 店仓范围与 ERP 授权的交集（Q-038、Q-045）。

先按交集过滤店仓，再计数、分页或汇总；缺映射或接口被 ERP 明确拒绝
即停止，禁止换高权账号重试。身份不明或授权无效一律按拒绝处理，不暴露
AttributeError 等实现细节。
"""

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, FrozenSet, Iterable, Mapping, NamedTuple, Tuple

from .identity import ControlledIdentity, PermissionDenied, StoreKey, freeze_grants, require_identity


class MissingErpMapping(PermissionDenied):
    """ERP 侧没有该身份的授权映射：按拒绝停止，不回退到其他账号。"""


@dataclass(frozen=True)
class ErpAuthorization:
    """ERP 侧对某个身份的授权：店仓范围与允许调用的接口。"""

    stores: FrozenSet[StoreKey] = frozenset()
    allowed_interfaces: FrozenSet[str] = field(default=frozenset())

    def __post_init__(self) -> None:
        object.__setattr__(self, "stores", freeze_grants(self.stores, allow_pairs=True))
        object.__setattr__(self, "allowed_interfaces", freeze_grants(self.allowed_interfaces))


class ErpRegistry:
    """ERP 侧身份映射与授权表。离线场景由受控夹具提供。构造后只读。"""

    def __init__(self, authorizations: Mapping[str, ErpAuthorization]):
        self._authorizations: Mapping[str, ErpAuthorization] = MappingProxyType(
            dict(authorizations)
        )

    def authorization_for(self, identity: ControlledIdentity) -> ErpAuthorization:
        """返回该身份的 ERP 授权；无映射即停止并提示缺少映射。"""
        identity = require_identity(identity)
        authorization = self._authorizations.get(identity.identity_id)
        if authorization is None:
            raise MissingErpMapping(
                f"缺少映射：身份 {identity.identity_id} 未在 ERP 授权，操作停止"
            )
        return authorization


def effective_stores(
    identity: ControlledIdentity,
    authorization: ErpAuthorization,
) -> FrozenSet[StoreKey]:
    """Agent 业务店仓范围 ∩ ERP 授权店仓范围。"""
    identity = require_identity(identity)
    if not isinstance(authorization, ErpAuthorization):
        raise PermissionDenied("ERP 授权无效，店仓范围计算被拒绝")
    return frozenset(identity.stores) & frozenset(authorization.stores)


class StoreSummary(NamedTuple):
    """可信适配层标明的店铺汇总行，兼容同字段的既有命名元组。"""

    store: str
    metric: str
    amount: int


def filter_records(
    records: Iterable[Any],
    allowed_stores: Iterable[StoreKey],
) -> Tuple[Any, ...]:
    """按交集过滤。店铺汇总使用 StoreSummary，未适配的仓库别名不参与授权。
    仓库明细须带 ``warehouse``，双方均须明确授权 (store, warehouse)。

    返回元组；调用方的计数、分页与汇总都应基于本结果而非原始输入。
    """
    if allowed_stores is None or isinstance(allowed_stores, str):
        raise PermissionDenied("店仓范围缺失，数据读取被拒绝")
    allowed = frozenset(allowed_stores)
    # 只有店铺维度的记录沿用店铺授权。仓库记录必须匹配完整组合。
    visible = []
    for record in records:
        store = getattr(record, "store", None)
        if not isinstance(store, str) or not store.strip():
            continue
        if any(hasattr(record, alias) for alias in (
            "warehouse_id", "warehouse_code", "shipping_warehouse"
        )):
            continue
        key: StoreKey
        if hasattr(record, "warehouse"):
            warehouse = record.warehouse
            if not isinstance(warehouse, str) or not warehouse.strip():
                continue
            key = (store, warehouse)
        elif isinstance(record, tuple) and getattr(type(record), "_fields", None) == StoreSummary._fields:
            key = store
        else:
            continue
        if key in allowed:
            visible.append(record)
    return tuple(visible)


def require_erp_interface(
    authorization: ErpAuthorization,
    interface: str,
) -> None:
    """ERP 允许该接口才放行；明确拒绝即停止，不重试。"""
    if not isinstance(authorization, ErpAuthorization):
        raise PermissionDenied("ERP 授权无效，操作被拒绝")
    if interface not in authorization.allowed_interfaces:
        raise PermissionDenied(
            f"ERP 拒绝接口 {interface}，操作停止且不以高权账号重试"
        )
