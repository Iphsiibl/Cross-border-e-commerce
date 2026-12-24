"""FR-049 / FR-050 差异表生成与排序（T-105）。

输入为 T-104 的对账结果与固定快照：
- 只列非零差额；每条差异带原单号、原记录 ID（结算明细记录 ID）、订单明细记录 ID；
- 费率版本沿用 FR-048 的适用证据与待核对标记；缺费率只标「待核对」，不形成已证实原因；
- 缺商品成本等经济明细订单标注「缺明细」，不按 0 计算利润；
- 排序依次按金额影响降序、证据完整度降序、解决期限升序，三者相同保持原记录顺序；
  置信度不参与排序，无依据置信度标注「置信度无依据，不参与排序」。
只读纯函数，无共享可变状态。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from finance.match import (
    PENDING_REVIEW_MARK as MATCH_PENDING_REVIEW_MARK,
    DifferenceRow,
    ReconciliationResult,
    ReconciliationSnapshot,
)

from .model import (
    MISSING_DETAIL_MARK,
    MISSING_DETAIL_TABLE_NOTE,
    UNGROUNDED_CONFIDENCE_MARK,
    DifferenceEntry,
    DifferenceMetadata,
    DifferenceTable,
    EvidenceSource,
    _optional_text,
)

__all__ = ["build_difference_table"]


def _normalize_missing_costs(
    snapshot: ReconciliationSnapshot, missing_costs: object
) -> dict[str, tuple[str, ...]]:
    if missing_costs is None:
        return {}
    if isinstance(missing_costs, (str, bytes)) or not isinstance(missing_costs, Mapping):
        raise TypeError("missing_costs 必须是订单号到缺明细项的映射")
    known_orders = {
        order.order_no
        for order in snapshot.orders
        if isinstance(order.order_no, str) and order.order_no.strip()
    }
    normalized: dict[str, tuple[str, ...]] = {}
    for order_no, items in missing_costs.items():
        if not isinstance(order_no, str) or not order_no.strip():
            raise ValueError("缺明细订单号必须是非空字符串")
        if order_no not in known_orders:
            raise ValueError(f"缺明细订单号 {order_no} 不在快照订单中")
        if isinstance(items, (str, bytes)) or not isinstance(items, Iterable):
            raise TypeError(f"订单 {order_no} 的缺明细项必须是字符串列表")
        item_list: list[str] = []
        for item in items:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"订单 {order_no} 的缺明细项必须是非空字符串")
            if item not in item_list:
                item_list.append(item)
        if not item_list:
            raise ValueError(f"订单 {order_no} 的缺明细项不能为空")
        normalized[order_no] = tuple(item_list)
    return normalized


def _find_record(records, order_no, record_id, label):
    matches = [
        record
        for record in records
        if record.record_id == record_id and record.order_no == order_no
    ]
    if not matches:
        raise LookupError(
            f"快照中找不到订单 {order_no} 的{label}记录 {record_id}，无法生成可回溯差异"
        )
    if len(matches) > 1:
        raise LookupError(
            f"快照中订单 {order_no} 的{label}记录 {record_id} 不唯一，无法唯一回溯"
        )
    return matches[0]


def _default_hypothesis(
    pending_review: bool,
    rate_version: str | None,
) -> str:
    if pending_review or rate_version is None:
        return "缺少适用费率版本，差额原因待核实"
    return f"实际结算与订单预期不一致，需按费率版本 {rate_version} 核对费用明细"


def _default_next_evidence(
    pending_review: bool,
    order_no: str,
    order_record_id: str,
    settlement_record_id: str,
) -> str:
    if pending_review:
        return (
            f"补齐订单 {order_no} 的适用费率版本与费用明细依据"
            f"（订单明细 {order_record_id}、结算明细 {settlement_record_id}）"
        )
    return (
        f"调取订单 {order_no} 的订单明细 {order_record_id} 与"
        f"结算明细 {settlement_record_id} 核对"
    )


def _default_evidence_completeness(
    rate_version: str | None,
    rate_evidence: tuple[str, ...],
    missing_detail: bool,
) -> int:
    """默认证据完整度 0～100：原记录可回溯 50，适用费率 25，费率依据 25；缺明细上限 25。"""
    score = 50
    if rate_version is not None:
        score += 25
    if rate_evidence:
        score += 25
    if missing_detail:
        score = min(score, 25)
    return score


def _collect_rate_evidence(order, settlement) -> tuple[str, ...]:
    texts: list[str] = []
    for value in (order.rate_evidence, settlement.rate_evidence):
        text = _optional_text(value, "rate_evidence")
        if text is not None and text not in texts:
            texts.append(text)
    return tuple(texts)


def _sort_key(entry: DifferenceEntry, original_index: int):
    deadline_key = (0, entry.deadline) if entry.deadline is not None else (1, "")
    return (
        entry.currency,
        entry.impact_amount.copy_negate(),
        -entry.evidence_completeness,
        deadline_key,
        original_index,
    )


def build_difference_table(
    result: ReconciliationResult,
    snapshot: ReconciliationSnapshot,
    *,
    metadata: Iterable[DifferenceMetadata] = (),
    missing_costs: Mapping[str, Iterable[str]] | None = None,
) -> DifferenceTable:
    """由对账结果与快照生成可回溯、已排序的差异表。只读。"""
    if not isinstance(result, ReconciliationResult):
        raise TypeError("result 只接受 finance.match.ReconciliationResult")
    if not isinstance(snapshot, ReconciliationSnapshot):
        raise TypeError("snapshot 只接受 finance.match.ReconciliationSnapshot")
    if result.snapshot_id != snapshot.snapshot_id:
        raise ValueError("对账结果与快照标识不一致，无法保证差异可回溯")

    if metadata is None:
        metadata_items: list[DifferenceMetadata] = []
    elif isinstance(metadata, (str, bytes)):
        raise TypeError("metadata 必须是 finance.differences.DifferenceMetadata 序列")
    else:
        metadata_items = list(metadata)
    meta_by_key: dict[tuple[str, str], DifferenceMetadata] = {}
    for item in metadata_items:
        if not isinstance(item, DifferenceMetadata):
            raise TypeError("metadata 每项必须是 finance.differences.DifferenceMetadata")
        key = (item.order_no, item.record_id)
        if key in meta_by_key:
            raise ValueError(f"同一差异存在重复元数据：订单 {key[0]} 记录 {key[1]}")
        meta_by_key[key] = item

    missing_map = _normalize_missing_costs(snapshot, missing_costs)

    entries: list[DifferenceEntry] = []
    excluded_zero_count = 0
    pending_rate_orders: set[str] = set()
    missing_detail_entry_count = 0

    for row in result.differences:
        if not isinstance(row, DifferenceRow):
            raise TypeError("对账结果 differences 每项必须是 finance.match.DifferenceRow")
        if row.difference == 0:
            excluded_zero_count += 1
            continue

        key = (row.order_no, row.record_id)
        meta = meta_by_key.pop(key, None)
        order_record = _find_record(
            snapshot.orders, row.order_no, row.order_record_id, "订单明细"
        )
        settlement_record = _find_record(
            snapshot.settlements, row.order_no, row.settlement_record_id, "结算明细"
        )

        rate_version = row.rate_version
        pending_review = bool(
            row.pending_review or rate_version is None or row.mark == MATCH_PENDING_REVIEW_MARK
        )
        missing_items = missing_map.get(row.order_no, ())
        missing_detail = bool(missing_items)

        marks: list[str] = []
        if pending_review:
            marks.append(MATCH_PENDING_REVIEW_MARK)
        if missing_detail:
            marks.append(MISSING_DETAIL_MARK)

        confirmed_cause = meta.confirmed_cause if meta is not None else None
        if confirmed_cause is not None and pending_review:
            raise ValueError(
                f"订单 {row.order_no} 记录 {row.record_id} 缺适用费率版本，"
                "只能标记待核对，不能填写已证实原因"
            )

        hypothesis = (
            meta.hypothesis
            if meta is not None and meta.hypothesis is not None
            else _default_hypothesis(pending_review, rate_version)
        )
        next_evidence = (
            meta.next_evidence
            if meta is not None and meta.next_evidence is not None
            else _default_next_evidence(
                pending_review,
                row.order_no,
                row.order_record_id,
                row.settlement_record_id,
            )
        )

        rate_evidence = _collect_rate_evidence(order_record, settlement_record)
        evidence_source = EvidenceSource(
            order_no=row.order_no,
            order_record_id=row.order_record_id,
            settlement_record_id=row.settlement_record_id,
            rate_version=rate_version,
            order_rate_version=row.order_rate_version,
            settlement_rate_version=row.settlement_rate_version,
            rate_evidence=rate_evidence,
        )

        if meta is not None and meta.impact_amount is not None:
            impact_amount = meta.impact_amount
        else:
            impact_amount = row.difference.copy_abs()

        if meta is not None and meta.evidence_completeness is not None:
            evidence_completeness = meta.evidence_completeness
        else:
            evidence_completeness = _default_evidence_completeness(
                rate_version, rate_evidence, missing_detail
            )

        deadline = meta.deadline if meta is not None else None
        confidence = meta.confidence if meta is not None else None
        confidence_basis = (
            meta.confidence_basis if meta is not None else None
        )
        confidence_note = (
            UNGROUNDED_CONFIDENCE_MARK
            if confidence is not None and confidence_basis is None
            else None
        )

        missing_detail_note = (
            f"缺明细：缺{'、'.join(missing_items)}，不按 0 计算利润，待补齐后复核"
            if missing_detail
            else None
        )

        if pending_review:
            pending_rate_orders.add(row.order_no)
        if missing_detail:
            missing_detail_entry_count += 1

        entries.append(
            DifferenceEntry(
                source_order_no=row.order_no,
                source_record_id=row.record_id,
                order_record_id=row.order_record_id,
                settlement_record_id=row.settlement_record_id,
                transaction_type=row.transaction_type,
                currency=row.currency,
                period=row.period,
                expected=row.expected,
                actual=row.actual,
                difference=row.difference,
                unit=row.unit,
                rate_version=rate_version,
                order_rate_version=row.order_rate_version,
                settlement_rate_version=row.settlement_rate_version,
                pending_review=pending_review,
                marks=tuple(marks),
                missing_detail=missing_detail,
                missing_items=missing_items,
                missing_detail_note=missing_detail_note,
                evidence_source=evidence_source,
                confirmed_cause=confirmed_cause,
                hypothesis=hypothesis,
                next_evidence=next_evidence,
                impact_amount=impact_amount,
                evidence_completeness=evidence_completeness,
                deadline=deadline,
                confidence=confidence,
                confidence_basis=confidence_basis,
                confidence_note=confidence_note,
            )
        )

    if meta_by_key:
        unknown = "、".join(
            f"{order_no}/{record_id}" for order_no, record_id in sorted(meta_by_key)
        )
        raise ValueError(f"元数据指向不存在的差异：{unknown}")

    indexed = list(enumerate(entries))
    indexed.sort(key=lambda pair: _sort_key(pair[1], pair[0]))
    sorted_entries = tuple(entry for _, entry in indexed)

    missing_detail_orders = tuple(sorted(missing_map))
    missing_items_set: set[str] = set()
    for items in missing_map.values():
        missing_items_set.update(items)
    missing_detail_items = tuple(sorted(missing_items_set))
    missing_details = tuple((order_no, missing_map[order_no]) for order_no in missing_detail_orders)
    pending_orders = tuple(sorted(pending_rate_orders))
    required_scope = tuple(
        sorted(set(missing_detail_orders) | set(pending_orders))
    )
    missing_detail_note = MISSING_DETAIL_TABLE_NOTE if missing_map else None

    return DifferenceTable(
        snapshot_id=result.snapshot_id,
        cutoff=result.cutoff,
        status=result.status,
        entries=sorted_entries,
        stop_reasons=result.stop_reasons,
        required_items=result.required_items,
        missing_detail_orders=missing_detail_orders,
        missing_detail_items=missing_detail_items,
        missing_details=missing_details,
        pending_rate_orders=pending_orders,
        required_order_scope=required_scope,
        missing_detail_entry_count=missing_detail_entry_count,
        excluded_zero_count=excluded_zero_count,
        missing_detail_note=missing_detail_note,
    )
