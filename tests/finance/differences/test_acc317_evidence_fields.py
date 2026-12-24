"""ACC-317：已证实原因、待验证假设、下一步取证分列，且每条差异必须带记录键。

验收原文（specs/assets/FR-049.yaml）：
每条差异的 confirmed_cause、hypothesis、next_evidence 三个字段分列，
confirmed_cause 为空时 hypothesis 与 next_evidence 非空；
差异表中不存在只含文字说明而无记录键的条目。
"""

from dataclasses import replace

import pytest

from finance.differences import (
    DifferenceMetadata,
    EvidenceSource,
    build_difference_table,
)


def test_acc317_three_fields_are_separate_and_nonempty_when_unconfirmed(first_batch):
    snapshot, result = first_batch
    table = build_difference_table(result, snapshot)

    assert len(table.entries) == 2
    for entry in table.entries:
        data = entry.to_dict()
        assert "confirmed_cause" in data
        assert "hypothesis" in data
        assert "next_evidence" in data
        assert data["confirmed_cause"] is None
        assert data["hypothesis"]
        assert data["next_evidence"]
        # 三类字段各自独立，不是同一段文字的复制。
        assert data["hypothesis"] != data["next_evidence"]
        # 禁止把纯语言解释当作证据：证据来源必须带原记录键。
        assert entry.source_order_no
        assert entry.source_record_id
        assert entry.order_record_id
        assert entry.settlement_record_id
        references = data["evidence_source"]["references"]
        assert f"order:{entry.source_order_no}/{entry.order_record_id}" in references
        assert (
            f"settlement:{entry.source_order_no}/{entry.settlement_record_id}"
            in references
        )
        assert data["record_key"]
        assert data["query"]["order_no"] == entry.source_order_no
        assert data["query"]["record_id"] == entry.source_record_id


def test_acc317_metadata_hypothesis_and_next_evidence_are_used_or_defaulted(
    first_batch,
):
    snapshot, result = first_batch
    metadata = DifferenceMetadata(
        order_no="O1",
        record_id="SET-1-S2",
        hypothesis="可能为费率档位变化导致少结算",
        next_evidence="调取 fee-2026.09 费率表与物流尺寸记录",
    )
    table = build_difference_table(result, snapshot, metadata=(metadata,))
    row = next(
        item for item in table.entries if item.source_record_id == "SET-1-S2"
    )
    assert row.confirmed_cause is None
    assert row.hypothesis == "可能为费率档位变化导致少结算"
    assert row.next_evidence == "调取 fee-2026.09 费率表与物流尺寸记录"

    blank = DifferenceMetadata(
        order_no="O2",
        record_id="SET-2-R1",
        hypothesis="   ",
        next_evidence="",
    )
    table = build_difference_table(result, snapshot, metadata=(blank,))
    pending = next(
        item for item in table.entries if item.source_record_id == "SET-2-R1"
    )
    assert pending.confirmed_cause is None
    assert pending.hypothesis.strip()
    assert pending.next_evidence.strip()


def test_acc317_entry_without_record_keys_or_evidence_is_rejected(first_batch):
    snapshot, result = first_batch
    entry = build_difference_table(result, snapshot).entries[0]

    with pytest.raises(ValueError):
        replace(entry, source_order_no="")
    with pytest.raises(ValueError):
        replace(entry, source_record_id=" ")
    with pytest.raises(ValueError):
        replace(entry, order_record_id="")
    with pytest.raises(ValueError):
        replace(entry, settlement_record_id=None)
    with pytest.raises(ValueError):
        replace(entry, hypothesis="")
    with pytest.raises(ValueError):
        replace(entry, next_evidence="   ")
    with pytest.raises(ValueError):
        EvidenceSource(
            order_no="O1",
            order_record_id="",
            settlement_record_id="SET-1",
        )
    with pytest.raises(ValueError):
        EvidenceSource(
            order_no="O1",
            order_record_id="ORD-1",
            settlement_record_id="",
        )
    with pytest.raises(ValueError):
        replace(entry, evidence_source="纯语言解释，无记录键")


def test_acc317_confirmed_cause_blank_is_normalized_to_none(first_batch):
    snapshot, result = first_batch
    metadata = DifferenceMetadata(
        order_no="O1",
        record_id="SET-1-S2",
        confirmed_cause="   ",
    )
    row = build_difference_table(result, snapshot, metadata=(metadata,)).entries[0]
    assert row.confirmed_cause is None
    assert row.hypothesis and row.next_evidence
    assert row.to_dict()["confirmed_cause"] is None
