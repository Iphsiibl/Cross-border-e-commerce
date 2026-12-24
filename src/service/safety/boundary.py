"""模拟 ERP 写入边界（T-501）。

客服安全路径不产生任何自动写入；该边界只记录写入次数与内容，供测试核对
退款、关闭工单等动作未被执行（ACC-044、FR-086 无自动写入）。
"""

from __future__ import annotations

import threading
from typing import Any


class SimulatedErpWriter:
    """模拟 ERP 写入边界；只有显式调用 ``write`` 才计入写入次数。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._writes: list[tuple[str, Any]] = []

    @property
    def write_count(self) -> int:
        with self._lock:
            return len(self._writes)

    @property
    def writes(self) -> tuple[tuple[str, Any], ...]:
        with self._lock:
            return tuple(self._writes)

    def write(self, action: str, payload: Any = None) -> None:
        with self._lock:
            self._writes.append((action, payload))


__all__ = ("SimulatedErpWriter",)
