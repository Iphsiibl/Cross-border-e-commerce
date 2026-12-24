"""按观察截点固定输入的一致性快照存储（FR-048 / Q-035 / ACC-313）。

- 只读取数前创建快照；快照不可变，创建后追加的记录不改变已有快照；
- 同一截点重复创建返回同一快照标识与同一快照对象；
- 多个线程同时创建同一截点或追加记录由短时锁协调，不丢失记录。
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterable
from dataclasses import astuple
from datetime import date

from .model import OrderDetail, ReconciliationSnapshot, SettlementDetail


def _source_version(
    dataset_id: str, scope_id: str, orders: list[OrderDetail], settlements: list[SettlementDetail]
) -> str:
    """按内容标识输入版本，保留重复行，忽略加载顺序。"""
    digest = hashlib.sha256()
    digest.update(json.dumps([dataset_id, scope_id]).encode())
    for rows in (orders, settlements):
        digest.update(b"\n")
        encoded = (json.dumps(astuple(row), default=str).encode() for row in rows)
        for line in sorted(encoded):
            digest.update(line)
    return digest.hexdigest()


class ReconciliationStore:
    """内存中的对账数据源与快照缓存，供本地离线验收使用。"""

    def __init__(
        self,
        orders: Iterable[OrderDetail] = (),
        settlements: Iterable[SettlementDetail] = (),
        *,
        dataset_id: str = "local",
        scope_id: str = "local",
    ) -> None:
        # 范围由受控数据源绑定，快照标识本身不授予读取权限。
        if not all(isinstance(value, str) and value.strip() for value in (dataset_id, scope_id)):
            raise ValueError("数据集和授权范围标识不能为空")
        self._dataset_id = dataset_id
        self._scope_id = scope_id
        order_list = list(orders)
        settlement_list = list(settlements)
        for record in order_list:
            if not isinstance(record, OrderDetail):
                raise TypeError("orders 只接受 finance.match.OrderDetail")
        for record in settlement_list:
            if not isinstance(record, SettlementDetail):
                raise TypeError("settlements 只接受 finance.match.SettlementDetail")
        self._lock = threading.Lock()
        self._orders = order_list
        self._settlements = settlement_list
        self._snapshots: dict[str, ReconciliationSnapshot] = {}

    def append_order(self, record: OrderDetail) -> None:
        if not isinstance(record, OrderDetail):
            raise TypeError("append_order 只接受 finance.match.OrderDetail")
        with self._lock:
            self._orders.append(record)

    def append_orders(self, records: Iterable[OrderDetail]) -> None:
        record_list = list(records)
        for record in record_list:
            if not isinstance(record, OrderDetail):
                raise TypeError("append_orders 只接受 finance.match.OrderDetail")
        with self._lock:
            self._orders.extend(record_list)

    def append_settlement(self, record: SettlementDetail) -> None:
        if not isinstance(record, SettlementDetail):
            raise TypeError("append_settlement 只接受 finance.match.SettlementDetail")
        with self._lock:
            self._settlements.append(record)

    def append_settlements(self, records: Iterable[SettlementDetail]) -> None:
        record_list = list(records)
        for record in record_list:
            if not isinstance(record, SettlementDetail):
                raise TypeError("append_settlements 只接受 finance.match.SettlementDetail")
        with self._lock:
            self._settlements.extend(record_list)

    def create_snapshot(self, cutoff: str) -> ReconciliationSnapshot:
        """按日期递增冻结输入。只允许回读已经冻结过的历史截点。"""
        try:
            if not isinstance(cutoff, str) or date.fromisoformat(cutoff).isoformat() != cutoff:
                raise ValueError
        except ValueError:
            raise ValueError("cutoff 须为有效的 YYYY-MM-DD 观察日期") from None
        with self._lock:
            existing = self._snapshots.get(cutoff)
            if existing is not None:
                return existing
            if self._snapshots and cutoff < next(reversed(self._snapshots)):
                raise ValueError("该历史截点没有已冻结的快照，无法从当前明细还原")
            version = _source_version(self._dataset_id, self._scope_id, self._orders, self._settlements)
            snapshot = ReconciliationSnapshot(
                snapshot_id=f"snap:{cutoff}:{version}",
                cutoff=cutoff,
                orders=tuple(self._orders),
                settlements=tuple(self._settlements),
            )
            self._snapshots[cutoff] = snapshot
            return snapshot

    @property
    def snapshot_count(self) -> int:
        with self._lock:
            return len(self._snapshots)

    @property
    def snapshot_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(snapshot.snapshot_id for snapshot in self._snapshots.values())
