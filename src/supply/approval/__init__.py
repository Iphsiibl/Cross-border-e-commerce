"""审批状态机与动作账本（T-307，FR-032、FR-033）。

公开接口：
- 状态与数据：``ApprovalState`` / ``ApprovalForm`` / ``ApprovedStep`` /
  ``LedgerRecord`` / ``LedgerActionType`` / ``LedgerOutcome``。
- 异常：``ApprovalError`` / ``ApprovalStateError`` / ``PolicyVersionError``；
  越权审批节点与发起人自审复用 T-301 的 ``PermissionDenied``。
- 控制面：``ControlPlane`` 持有同进程内的审批单与只追加账本，提供
  ``create_approval`` / ``submit`` / ``approve`` / ``reject`` / ``execute``
  以及受控动作入账 ``record_action``、判定入账 ``record_policy_decision``。
- 发布清单：``DEFAULT_RELEASE_MANIFEST`` 同时登记 T-306 的阈值与审批矩阵
  （``supply_route_v1.0``）；缺版本、未登记或清单不完整时禁止写入。
- 范围提示：``LEDGER_RESTART_NOTICE`` 声明首版账本仅同进程内存保留（Q-027）。

口径与边界：
- 审批按节点授权（Q-014），业务角色不自动获得审批权；发起人不得自审；
  多审按链顺序串行，节点人员互异，任一驳回即停（REJECTED 为终态）。
- 未批准即执行、越权审批、发起人自审均抛可读异常，状态不变，不调用模拟
  ERP 写入，也不追加迁移记录（ACC-026）。
- 每次审批迁移写入一条账本记录。独立演练记 ``approval_execute``，
  模拟 ERP 写入成功由 execute 记 ``erp_write``（ACC-221、ACC-222）。拒绝/停止的策略判定与付款 deny 同样
  留痕（FR-033、ACC-223）。
- 审批单、账本与序号由同一短时写锁保护，锁内校验、构造完整变更并原子发布；
  并发批准同一审批单只有一次生效（ACC-221）。
"""

from .control import ControlPlane
from .models import (
    LEDGER_RESTART_NOTICE,
    ApprovalError,
    ApprovalForm,
    ApprovalState,
    ApprovalStateError,
    ApprovedStep,
    LedgerActionType,
    LedgerOutcome,
    LedgerRecord,
    PolicyVersionError,
)
from .release import DEFAULT_RELEASE_MANIFEST

__all__ = [
    "ApprovalError",
    "ApprovalForm",
    "ApprovalState",
    "ApprovalStateError",
    "ApprovedStep",
    "ControlPlane",
    "DEFAULT_RELEASE_MANIFEST",
    "LEDGER_RESTART_NOTICE",
    "LedgerActionType",
    "LedgerOutcome",
    "LedgerRecord",
    "PolicyVersionError",
]
