"""src.access.scope：受控身份、角色操作授权与店仓范围交集（FR-036）。

公开接口：
- ``PermissionDenied`` / ``MissingErpMapping``：拒绝与缺映射停止。
- ``Role`` / ``ControlledIdentity`` / ``IdentityRegistry``：受控身份与密钥绑定。
- ``Action`` / ``authorize``：角色 × 操作授权矩阵与审批节点授权。
- ``ErpAuthorization`` / ``ErpRegistry`` / ``effective_stores`` /
  ``StoreSummary`` / ``filter_records`` / ``require_erp_interface``：店仓交集与 ERP 接口限制。

身份不明、非法角色、非法操作一律抛 ``PermissionDenied``，不暴露实现细节。
"""

from .erp_scope import (
    ErpAuthorization,
    ErpRegistry,
    StoreSummary,
    MissingErpMapping,
    effective_stores,
    filter_records,
    require_erp_interface,
)
from .identity import (
    ControlledIdentity,
    IdentityRegistry,
    PermissionDenied,
    Role,
)
from .policy import Action, authorize

__all__ = [
    "Action",
    "ControlledIdentity",
    "ErpAuthorization",
    "ErpRegistry",
    "StoreSummary",
    "IdentityRegistry",
    "MissingErpMapping",
    "PermissionDenied",
    "Role",
    "authorize",
    "effective_stores",
    "filter_records",
    "require_erp_interface",
]
