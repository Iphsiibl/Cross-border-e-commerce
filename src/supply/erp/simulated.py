"""本地模拟 ERP：主数据校验、按幂等键去重与故障注入（T-309，FR-028）。

Q-005 只接本地模拟 ERP，不连接真实外部服务。写入规则：
- 供应商必须存在于模拟 ERP 主数据，采购数量必须大于 0，否则明确拒绝且
  不保存任何 ERP 记录；
- 同幂等键只生成一次 PO 号，重复调用返回同一记录（重复回执）；
- ``fail_next`` 可在测试中注入明确拒绝、提交前回执不明、提交后回执不明，
  用于验证「拒绝和回执不明均不标已执行」与「回执不明先同键核查不重复写入」。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from threading import RLock

from .models import (
    DEFAULT_CONFIRMED_MESSAGE,
    DEFAULT_MASTER_SUPPLIERS,
    FAULT_MODES,
    FAULT_REJECT,
    FAULT_UNKNOWN_AFTER_COMMIT,
    FAULT_UNKNOWN_BEFORE_COMMIT,
    ErpInputError,
    ErpOrderRecord,
    ErpReceiptUnknown,
    ErpRejected,
    ErpRejectionDetail,
)

__all__ = ["LocalSimulatedErp"]


@dataclass(frozen=True)
class _ErpFault:
    mode: str
    key: str | None
    message: str | None


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ErpInputError(f"{label}必须是非空白文本")
    return value


def _require_total(value: object) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return Decimal(value)
    raise ErpInputError("采购单金额 total 必须为 Decimal 或整数")


class LocalSimulatedErp:
    """同进程内存中的模拟 ERP（ADR-0001、Q-005、FR-028）。"""

    def __init__(
        self,
        *,
        master_suppliers: Iterable[str] = DEFAULT_MASTER_SUPPLIERS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if isinstance(master_suppliers, (str, bytes)) or not isinstance(
            master_suppliers, Iterable
        ):
            raise ErpInputError("模拟 ERP 主数据供应商必须是字符串集合")
        suppliers: list[str] = []
        for item in master_suppliers:
            if not isinstance(item, str) or not item.strip():
                raise ErpInputError("模拟 ERP 主数据供应商标识无效")
            suppliers.append(item)
        self._master_suppliers: frozenset[str] = frozenset(suppliers)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = RLock()
        self._by_key: dict[str, ErpOrderRecord] = {}
        self._records: list[ErpOrderRecord] = []
        self._faults: list[_ErpFault] = []
        self._write_calls = 0

    # ------------------------------------------------------------------
    # 只读查询
    # ------------------------------------------------------------------

    @property
    def master_suppliers(self) -> frozenset[str]:
        """模拟 ERP 主数据中的供应商集合（只读）。"""
        return self._master_suppliers

    @property
    def records(self) -> tuple[ErpOrderRecord, ...]:
        """按创建顺序返回模拟 ERP 中已经落库的 PO 记录。"""
        with self._lock:
            return tuple(self._records)

    @property
    def write_calls(self) -> int:
        """写入接口被调用的总次数（含被拒绝与回执不明的尝试）。"""
        with self._lock:
            return self._write_calls

    def lookup_by_key(self, key: object) -> ErpOrderRecord | None:
        """按幂等键核查 ERP 是否已有落库 PO；空键或未知键返回 None。"""
        if not isinstance(key, str) or not key.strip():
            return None
        with self._lock:
            return self._by_key.get(key)

    def orders_for_key(self, key: object) -> tuple[ErpOrderRecord, ...]:
        """返回某幂等键对应的 ERP 记录；同键最多 1 条。"""
        record = self.lookup_by_key(key)
        return () if record is None else (record,)

    def count_for_key(self, key: object) -> int:
        """返回某幂等键在 ERP 中的 PO 数量（同键只生成一次）。"""
        return len(self.orders_for_key(key))

    # ------------------------------------------------------------------
    # 测试故障注入
    # ------------------------------------------------------------------

    def fail_next(
        self,
        mode: str,
        *,
        key: str | None = None,
        message: str | None = None,
    ) -> None:
        """为下一次写入注入故障；``key`` 为空表示匹配任意键。"""
        if not isinstance(mode, str) or mode not in FAULT_MODES:
            raise ErpInputError("未知的模拟 ERP 故障模式，拒绝注入")
        if key is not None and (not isinstance(key, str) or not key.strip()):
            raise ErpInputError("故障注入的幂等键必须是非空白文本或 None")
        if message is not None and (
            not isinstance(message, str) or not message.strip()
        ):
            raise ErpInputError("故障注入的消息必须是非空白文本或 None")
        with self._lock:
            self._faults.append(_ErpFault(mode=mode, key=key, message=message))

    def _take_fault_locked(self, key: str) -> _ErpFault | None:
        for index, fault in enumerate(self._faults):
            if fault.key is None or fault.key == key:
                return self._faults.pop(index)
        return None

    def _now_locked(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ErpInputError("模拟 ERP 时间戳无效，须提供带时区的时间")
        return value

    def _build_record_locked(
        self,
        *,
        po_id: str,
        approval_id: str,
        key: str,
        supplier_id: str,
        qty: int,
        total: Decimal | None,
    ) -> ErpOrderRecord:
        return ErpOrderRecord(
            po_no=po_id,
            po_id=po_id,
            approval_id=approval_id,
            idempotency_key=key,
            supplier_id=supplier_id,
            qty=qty,
            total=total,
            status="confirmed",
            message=DEFAULT_CONFIRMED_MESSAGE,
            created_at=self._now_locked(),
        )

    # ------------------------------------------------------------------
    # 权威校验、幂等写入与回执
    # ------------------------------------------------------------------

    def write_order(self, order: object, approval: object | None = None) -> ErpOrderRecord:
        """写入一张采购单并返回 ERP 记录；同键返回同一记录。

        - 参数非法抛 ``ErpInputError``；
        - 数量小于等于 0 或供应商不在主数据抛 ``ErpRejected``（不落库）；
        - 回执不明抛 ``ErpReceiptUnknown``（可能已落库，需先同键核查）。
        """
        with self._lock:
            self._write_calls += 1
            po_id = _require_text(getattr(order, "po_id", None), "采购单编号 po_id")
            key = _require_text(
                getattr(order, "idempotency_key", None), "幂等键 idempotency_key"
            )
            supplier = _require_text(
                getattr(order, "supplier_id", None), "供应商 supplier_id"
            )
            qty = getattr(order, "qty", None)
            if isinstance(qty, bool) or not isinstance(qty, int):
                raise ErpInputError("采购数量 qty 必须是整数")
            approval_id_raw = (
                getattr(approval, "approval_id", None)
                if approval is not None
                else getattr(order, "approval_id", None)
            )
            if approval is not None and (
                not isinstance(approval_id_raw, str)
                or not approval_id_raw.strip()
            ):
                raise ErpInputError("审批单编号 approval_id 无效")
            approval_id = (
                approval_id_raw
                if isinstance(approval_id_raw, str)
                and approval_id_raw.strip()
                else ""
            )
            total = _require_total(getattr(order, "total", None))

            if qty <= 0:
                raise ErpRejected(
                    ErpRejectionDetail(
                        reason_code="invalid_quantity",
                        message="采购数量必须大于 0，模拟 ERP 拒绝写入",
                        supplier_id=supplier,
                        qty=qty,
                        idempotency_key=key,
                    )
                )
            if supplier not in self._master_suppliers:
                raise ErpRejected(
                    ErpRejectionDetail(
                        reason_code="supplier_not_in_master",
                        message=f"供应商 {supplier} 不在模拟 ERP 主数据，写入被拒绝",
                        supplier_id=supplier,
                        qty=qty,
                        idempotency_key=key,
                    )
                )

            existing = self._by_key.get(key)
            if existing is not None:
                return existing

            fault = self._take_fault_locked(key)
            if fault is not None:
                if fault.mode == FAULT_REJECT:
                    raise ErpRejected(
                        ErpRejectionDetail(
                            reason_code="erp_rejected",
                            message=fault.message or "模拟 ERP 明确拒绝写入",
                            supplier_id=supplier,
                            qty=qty,
                            idempotency_key=key,
                        )
                    )
                if fault.mode == FAULT_UNKNOWN_BEFORE_COMMIT:
                    raise ErpReceiptUnknown(
                        fault.message or "模拟 ERP 回执不明，结果待同键核查"
                    )
                if fault.mode == FAULT_UNKNOWN_AFTER_COMMIT:
                    record = self._build_record_locked(
                        po_id=po_id,
                        approval_id=approval_id,
                        key=key,
                        supplier_id=supplier,
                        qty=qty,
                        total=total,
                    )
                    self._by_key[key] = record
                    self._records.append(record)
                    raise ErpReceiptUnknown(
                        fault.message or "模拟 ERP 回执不明，结果待同键核查"
                    )

            record = self._build_record_locked(
                po_id=po_id,
                approval_id=approval_id,
                key=key,
                supplier_id=supplier,
                qty=qty,
                total=total,
            )
            self._by_key[key] = record
            self._records.append(record)
            return record
