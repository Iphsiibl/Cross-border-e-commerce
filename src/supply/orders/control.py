"""带采购单 ERP 写入守卫的受控控制面（T-308，FR-033、Q-053）。

不改动 T-307 的 ``ControlPlane``；在 orders 侧继承并拦截 ``execute``：
- 仅当审批引用已关联到本服务的采购单时运行守卫回调；独立演练审批保持
  T-307 原有行为（无店仓审批单由 T-307 自行校验）。
- 守卫拒绝时不调用 ``super().execute``：审批状态不变、不调用模拟 ERP 回调、
  不追加账本记录。
- 只有守卫放行且 T-307 实际完成模拟 ERP 写入（``erp_writer`` 非空）后，才
  调用观测回调记录一次可观测的 ERP 写入与回执。
- 守卫、观测回调与状态锁在首次绑定后冻结；``bind_erp_write_hooks`` 重复
  调用或由第二个 ``OrderService`` 接管一律拒绝并可读说明，避免公开接口把
  守卫静默改成无操作。

接入约束：
- 调用方必须通过 ``service.control.execute(...)`` 或
  ``service.execute_approved(...)`` 执行采购单的 ERP 写入。
- 不得绕过实例方法直接调用未绑定的基类方法
  （如 ``ControlPlane.execute(service.control, ...)``），也不得访问或改写
  私有属性来解除守卫；需要扩展接入方式时应先取得授权并补充约定。
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext

from supply.approval import ApprovalForm, ControlPlane

from .models import OrderInputError

__all__ = ["OrderControlPlane"]

ErpWriteGuard = Callable[[str], None]
ErpWriteObserver = Callable[[str, object], None]


class OrderControlPlane(ControlPlane):
    """带采购单 ERP 写入守卫与可观测写入计数的控制面。"""

    def __init__(
        self,
        *,
        erp_write_guard: ErpWriteGuard | None = None,
        erp_write_observer: ErpWriteObserver | None = None,
        state_lock: object = None,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)
        self._hooks_bound = False
        self._state_lock: object = None
        self._erp_write_guard: ErpWriteGuard | None = None
        self._erp_write_observer: ErpWriteObserver | None = None
        if erp_write_guard is not None or erp_write_observer is not None:
            self._bind_hooks(erp_write_guard, erp_write_observer, state_lock)

    def bind_erp_write_hooks(
        self,
        *,
        guard: ErpWriteGuard,
        observer: ErpWriteObserver,
        state_lock: object = None,
    ) -> None:
        """绑定采购单 ERP 写入守卫与观测回调；只能绑定一次。"""
        self._bind_hooks(guard, observer, state_lock)

    def _bind_hooks(
        self,
        guard: ErpWriteGuard | None,
        observer: ErpWriteObserver | None,
        state_lock: object,
    ) -> None:
        if self._hooks_bound:
            raise OrderInputError(
                "采购单 ERP 写入守卫已绑定，禁止重复绑定或由第二个服务接管"
            )
        if not callable(guard) or not callable(observer):
            raise OrderInputError(
                "采购单 ERP 写入守卫与观测回调必须均为可调用对象，拒绝绑定"
            )
        if state_lock is not None and not (
            hasattr(state_lock, "__enter__") and hasattr(state_lock, "__exit__")
        ):
            raise OrderInputError("采购单控制面状态锁无效，拒绝绑定")
        self._erp_write_guard = guard
        self._erp_write_observer = observer
        self._state_lock = state_lock
        self._hooks_bound = True

    def execute(
        self,
        approval_id: str,
        actor,
        *,
        erp_writer: Callable[[ApprovalForm], object] | None = None,
    ) -> ApprovalForm:
        lock_ctx = (
            self._state_lock
            if self._state_lock is not None
            else nullcontext()
        )
        with lock_ctx:
            guard = self._erp_write_guard
            if callable(guard):
                guard(approval_id)

            writer = erp_writer
            captured: list[object] = []
            if erp_writer is not None and callable(erp_writer):

                def _capture_receipt(form: ApprovalForm) -> object:
                    value = erp_writer(form)
                    captured.append(value)
                    return value

                writer = _capture_receipt

            form = super().execute(approval_id, actor, erp_writer=writer)
            observer = self._erp_write_observer
            if erp_writer is not None and callable(observer):
                receipt = captured[0] if captured else None
                observer(approval_id, receipt)
            return form
