"""带采购单 ERP 写入守卫的受控控制面（T-308，FR-033、Q-053）。

不改动 T-307 的 ``ControlPlane``；在 orders 侧继承并拦截 ``execute``：
- 仅当审批引用已关联到本服务的采购单时运行守卫回调；独立演练审批保持
  T-307 原有行为（无店仓审批单由 T-307 自行校验）。
- 守卫拒绝时不调用 ``super().execute``：审批状态不变、不调用模拟 ERP 回调、
  不追加账本记录。
- 只有守卫放行且 T-307 实际完成模拟 ERP 写入（``erp_writer`` 非空）后，才
  调用观测回调记录一次可观测的 ERP 写入。
"""

from __future__ import annotations

from collections.abc import Callable

from supply.approval import ApprovalForm, ControlPlane

__all__ = ["OrderControlPlane"]

ErpWriteGuard = Callable[[str], None]
ErpWriteObserver = Callable[[str], None]


class OrderControlPlane(ControlPlane):
    """带采购单 ERP 写入守卫与可观测写入计数的控制面。"""

    def __init__(
        self,
        *,
        erp_write_guard: ErpWriteGuard | None = None,
        erp_write_observer: ErpWriteObserver | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)
        self._erp_write_guard = erp_write_guard
        self._erp_write_observer = erp_write_observer

    def bind_erp_write_hooks(
        self,
        *,
        guard: ErpWriteGuard,
        observer: ErpWriteObserver,
    ) -> None:
        """绑定采购单 ERP 写入守卫与观测回调。"""
        self._erp_write_guard = guard
        self._erp_write_observer = observer

    def execute(
        self,
        approval_id: str,
        actor,
        *,
        erp_writer: Callable[[ApprovalForm], object] | None = None,
    ) -> ApprovalForm:
        if callable(self._erp_write_guard):
            self._erp_write_guard(approval_id)
        form = super().execute(approval_id, actor, erp_writer=erp_writer)
        if erp_writer is not None and callable(self._erp_write_observer):
            self._erp_write_observer(approval_id)
        return form
