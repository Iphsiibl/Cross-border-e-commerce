"""T-105 边界：金额契约、元数据校验、缺明细输入、确定性、并发与空结果。"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import threading

import pytest

from finance.differences import (
    DifferenceMetadata,
    build_difference_table,
    lookup_source_records,
)
from finance.match import ReconciliationSnapshot, reconcile_snapshot


def test_default_evidence_completeness_and_impact(first_batch):
    snapshot, result = first_batch
    table = build_difference_table(result, snapshot)
    without_rate = next(
        entry for entry in table.entries if entry.source_record_id == "SET-2-R1"
    )
    with_rate = next(
        entry for entry in table.entries if entry.source_record_id == "SET-1-S2"
    )
    assert with_rate.evidence_completeness == 75
    assert with_rate.impact_amount == Decimal("20")
    assert with_rate.to_dict()["impact"] == "20.00"
    assert with_rate.to_dict()["impact_cents"] == 2000
    assert with_rate.deadline is None
    assert with_rate.confidence is None
    assert without_rate.evidence_completeness == 50
    assert without_rate.impact_amount == Decimal("15")
    assert without_rate.rate_evidence == ()

    table_missing = build_difference_table(
        result, snapshot, missing_costs={"O2": ("商品成本",)}
    )
    missing = next(
        entry for entry in table_missing.entries if entry.source_record_id == "SET-2-R1"
    )
    assert missing.evidence_completeness == 25


def test_rate_evidence_text_raises_default_evidence_completeness(
    make_order, make_settlement, build_scenario
):
    order = make_order(
        "ORD-1",
        expected_amount="100",
        rate_version="v1",
        rate_evidence="费率表 v1 第 3 页",
    )
    settlement = make_settlement("SET-1", amount="90", rate_version="v1")
    snapshot, result, table = build_scenario([order], [settlement])
    row = table.entries[0]
    assert row.evidence_completeness == 100
    assert row.rate_evidence == ("费率表 v1 第 3 页",)
    assert "rate_evidence:费率表 v1 第 3 页" in row.to_dict()["evidence_source"]["references"]


def test_impact_amount_follows_money_contract_int_is_cents_and_float_rejected(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="100"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="110"),
        make_settlement("SET-2", order_no="O2", amount="120"),
    ]
    metadata = (
        DifferenceMetadata(order_no="O1", record_id="SET-1", impact_amount=50000),
    )
    snapshot, result, table = build_scenario(orders, settlements, metadata=metadata)
    first = next(entry for entry in table.entries if entry.source_order_no == "O1")
    assert first.impact_amount == Decimal("500.00")
    assert first.to_dict()["impact"] == "500.00"
    assert first.to_dict()["impact_cents"] == 50000

    with pytest.raises(ValueError):
        DifferenceMetadata(order_no="O1", record_id="SET-1", impact_amount=500.0)
    with pytest.raises(ValueError):
        DifferenceMetadata(order_no="O1", record_id="SET-1", impact_amount="abc")
    with pytest.raises(ValueError):
        DifferenceMetadata(order_no="O1", record_id="SET-1", impact_amount="-1")
    with pytest.raises(ValueError):
        DifferenceMetadata(order_no="O1", record_id="SET-1", impact_amount=True)


@pytest.mark.parametrize(
    "changes",
    [
        {"order_no": ""},
        {"order_no": "  "},
        {"record_id": ""},
        {"evidence_completeness": -1},
        {"evidence_completeness": 101},
        {"evidence_completeness": 70.5},
        {"evidence_completeness": True},
        {"evidence_completeness": "70"},
        {"deadline": "2026/10/01"},
        {"deadline": "2026-02-30"},
        {"deadline": "20261001"},
        {"deadline": ""},
        {"confidence": "1.01"},
        {"confidence": "-0.01"},
        {"confidence": "abc"},
        {"confidence": 0.98},
        {"confidence": True},
        {"confidence": 1},
        {"confirmed_cause": "有结论但无确认人"},
    ],
)
def test_metadata_rejects_invalid_fields(changes):
    base = {"order_no": "O1", "record_id": "SET-1"}
    base.update(changes)
    with pytest.raises(ValueError):
        DifferenceMetadata(**base)


def test_metadata_accepts_valid_boundaries():
    metadata = DifferenceMetadata(
        order_no="O1",
        record_id="SET-1",
        evidence_completeness=0,
        deadline="2024-02-29",
        confidence="0",
        confidence_basis="可解释依据",
        impact_amount="0",
    )
    assert metadata.evidence_completeness == 0
    assert metadata.deadline == "2024-02-29"
    assert metadata.confidence == Decimal("0")
    assert metadata.impact_amount == Decimal("0")

    full = DifferenceMetadata(order_no="O1", record_id="SET-1", evidence_completeness=100,
                              confidence=Decimal("1"))
    assert full.evidence_completeness == 100
    assert full.confidence == Decimal("1")


def test_build_rejects_wrong_types_mismatched_snapshot_duplicate_and_unknown_metadata(
    first_batch, make_order, make_settlement
):
    snapshot, result = first_batch
    other_store_snapshot = ReconciliationSnapshot(
        snapshot_id="snap:other",
        cutoff="2026-09-30",
        orders=(),
        settlements=(),
    )
    with pytest.raises(TypeError):
        build_difference_table("not-a-result", snapshot)
    with pytest.raises(TypeError):
        build_difference_table(result, "not-a-snapshot")
    with pytest.raises(ValueError):
        build_difference_table(result, other_store_snapshot)
    with pytest.raises(TypeError):
        build_difference_table(result, snapshot, metadata=("not-metadata",))

    duplicate = (
        DifferenceMetadata(order_no="O1", record_id="SET-1-S2"),
        DifferenceMetadata(order_no="O1", record_id="SET-1-S2", evidence_completeness=10),
    )
    with pytest.raises(ValueError):
        build_difference_table(result, snapshot, metadata=duplicate)

    unknown = (DifferenceMetadata(order_no="O404", record_id="SET-404"),)
    with pytest.raises(ValueError):
        build_difference_table(result, snapshot, metadata=unknown)

    zero_diff_snapshot = ReconciliationSnapshot(
        snapshot_id="snap:zero", cutoff="2026-09-30", orders=(), settlements=()
    )
    zero_result = reconcile_snapshot(zero_diff_snapshot)
    with pytest.raises(ValueError):
        build_difference_table(zero_result, zero_diff_snapshot, metadata=unknown)


@pytest.mark.parametrize(
    "missing_costs",
    [
        ["O2"],
        {"": ("商品成本",)},
        {"O2": "商品成本"},
        {"O2": ("",)},
        {"O2": ("商品成本", 123)},
        {"O404": ("商品成本",)},
        {"O2": 123},
    ],
)
def test_missing_costs_validation(first_batch, missing_costs):
    snapshot, result = first_batch
    with pytest.raises((TypeError, ValueError)):
        build_difference_table(result, snapshot, missing_costs=missing_costs)


def test_empty_snapshot_and_no_differences(make_order, make_settlement, build_scenario):
    snapshot, result, table = build_scenario([], [])
    assert table.status == "reconciled"
    assert table.entries == ()
    data = table.to_dict()
    assert data["differences"] == []
    assert data["total"] == 0
    assert data["missing_detail_orders"] == []
    assert data["missing_detail_items"] == []
    assert data["missing_detail_note"] is None
    assert data["required_order_scope"] == []
    assert data["excluded_zero_count"] == 0

    order = make_order("ORD-1", expected_amount="100")
    settlement = make_settlement("SET-1", amount="100")
    _, _, matched_only = build_scenario([order], [settlement])
    assert matched_only.entries == ()
    assert matched_only.to_dict()["total"] == 0


def test_result_is_read_only_deterministic_and_metadata_order_independent(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="200"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="600"),
        make_settlement("SET-2", order_no="O2", amount="700"),
    ]
    first_meta = DifferenceMetadata(
        order_no="O1", record_id="SET-1", evidence_completeness=80, deadline="2026-10-02"
    )
    second_meta = DifferenceMetadata(
        order_no="O2", record_id="SET-2", evidence_completeness=70, deadline="2026-10-01"
    )
    snapshot, result, table = build_scenario(
        orders, settlements, metadata=(first_meta, second_meta)
    )
    before_result = result.to_dict()
    before_snapshot = (snapshot.snapshot_id, snapshot.orders, snapshot.settlements)
    again = build_difference_table(
        result, snapshot, metadata=(second_meta, first_meta)
    )
    after_result = result.to_dict()
    assert table.to_dict() == again.to_dict()
    assert before_result == after_result
    assert before_snapshot == (snapshot.snapshot_id, snapshot.orders, snapshot.settlements)
    assert table.entries is not again.entries
    assert isinstance(table.entries, tuple)
    # 重复读取输出一致。
    assert table.to_dict() == table.to_dict()


def test_concurrent_build_and_lookup_are_consistent(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order(f"ORD-{index}", order_no=f"O{index}", expected_amount="100")
        for index in range(1, 7)
    ]
    settlements = [
        make_settlement(f"SET-{index}", order_no=f"O{index}", amount=str(100 + index))
        for index in range(1, 7)
    ]
    metadata = tuple(
        DifferenceMetadata(
            order_no=f"O{index}",
            record_id=f"SET-{index}",
            evidence_completeness=(index * 10) % 100,
            deadline=f"2026-10-0{index}",
        )
        for index in range(1, 7)
    )
    snapshot, result, table = build_scenario(orders, settlements, metadata=metadata)
    expected_table = table.to_dict()

    barrier = threading.Barrier(8)

    def build_once(_):
        barrier.wait()
        return build_difference_table(
            result, snapshot, metadata=metadata
        ).to_dict()

    entries = list(table.entries)
    with ThreadPoolExecutor(max_workers=8) as pool:
        built = list(pool.map(build_once, range(8)))
    assert all(item == expected_table for item in built)

    barrier2 = threading.Barrier(8)
    with ThreadPoolExecutor(max_workers=8) as pool:
        def run_lookup(index):
            entry = entries[index % len(entries)]
            barrier2.wait()
            trace = lookup_source_records(
                snapshot,
                order_no=entry.source_order_no,
                record_id=entry.source_record_id,
            )
            return trace.order.record_id, trace.settlement.record_id

        results = list(pool.map(run_lookup, range(8)))
    for index, (order_id, settlement_id) in enumerate(results):
        entry = entries[index % len(entries)]
        assert order_id == entry.order_record_id
        assert settlement_id == entry.settlement_record_id
