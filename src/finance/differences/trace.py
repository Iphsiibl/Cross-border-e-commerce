"""按原单号与原记录 ID 回溯原始订单 / 结算明细（FR-049 / ACC-316）。

只读：复用 T-104 的确定性匹配结果定位记录对，再从固定快照取回原始明细。
传入订单明细或结算明细任一记录 ID 均可唯一回溯；找不到或存在歧义时拒绝而非猜测。
"""

from __future__ import annotations

from finance.match import (
    ReconciliationSnapshot,
    reconcile_snapshot,
)

from .model import SourceRecordTrace, _require_text

__all__ = ["lookup_source_records"]


def _find_snapshot_record(records, order_no: str, record_id: str, label: str):
    matches = [
        record
        for record in records
        if record.record_id == record_id and record.order_no == order_no
    ]
    if not matches:
        raise LookupError(
            f"快照中找不到订单 {order_no} 的{label}记录 {record_id}"
        )
    if len(matches) > 1:
        raise LookupError(
            f"快照中订单 {order_no} 的{label}记录 {record_id} 不唯一，无法唯一回溯"
        )
    return matches[0]


def lookup_source_records(
    snapshot: ReconciliationSnapshot,
    *,
    order_no: str,
    record_id: str,
) -> SourceRecordTrace:
    """用原单号与任一原记录 ID 查回对应的订单明细与结算明细原始记录。"""
    if not isinstance(snapshot, ReconciliationSnapshot):
        raise TypeError("snapshot 只接受 finance.match.ReconciliationSnapshot")
    _require_text(order_no, "查询 order_no")
    _require_text(record_id, "查询 record_id")

    result = reconcile_snapshot(snapshot)
    if result.status == "stopped":
        detail = "；".join(result.stop_reasons)
        raise LookupError(f"快照对账未完成，无法回溯：{detail}")

    matches = [
        matched
        for matched in result.matched
        if matched.order_no == order_no
        and record_id in (matched.order_record_id, matched.settlement_record_id)
    ]
    if not matches:
        raise LookupError(
            f"未找到订单 {order_no} 记录 {record_id} 对应的匹配记录"
        )
    if len(matches) > 1:
        raise LookupError(
            f"订单 {order_no} 记录 {record_id} 对应多条匹配记录，无法唯一回溯"
        )
    matched = matches[0]
    order_record = _find_snapshot_record(
        snapshot.orders, order_no, matched.order_record_id, "订单明细"
    )
    settlement_record = _find_snapshot_record(
        snapshot.settlements, order_no, matched.settlement_record_id, "结算明细"
    )
    return SourceRecordTrace(
        order=order_record,
        settlement=settlement_record,
        matched=matched,
        query_order_no=order_no,
        query_record_id=record_id,
    )
