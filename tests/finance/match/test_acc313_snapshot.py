"""ACC-313：同一截点复用快照；追加的两条调整仅进入下一截点。

验收原文（specs/assets/FR-048.yaml）：
取数后追加 2 条调整记录再运行对账，同一快照下结果不变；以新截点运行时
2 条调整被纳入且输出来源快照标识不同；同一截点重复创建快照返回同一标识。
"""

import pytest

from finance.match import (
    OrderDetail,
    ReconciliationStore,
    SettlementDetail,
    reconcile_snapshot,
)


def _base_store():
    return ReconciliationStore(
        orders=[
            OrderDetail(
                "ORD-1",
                order_no="O1",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                expected_amount="600",
                rate_version="fee-v1",
            )
        ],
        settlements=[
            SettlementDetail(
                "SET-1",
                order_no="O1",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                amount="600",
                sign_semantics="收",
                rate_version="fee-v1",
            )
        ],
    )


def test_uncached_older_cutoff_cannot_capture_later_arrivals():
    store = _base_store()
    first = store.create_snapshot("2026-10-01")
    store.append_settlement(SettlementDetail("ADJ", "O1", "调整", "USD", "2026-09", "5", "扣"))
    with pytest.raises(ValueError, match="历史"):
        store.create_snapshot("2026-09-30")
    assert store.snapshot_ids == (first.snapshot_id,)
    assert len(store.create_snapshot("2026-10-02").settlements) == 2
    assert store.create_snapshot("2026-10-01") is first


def test_snapshot_id_distinguishes_source_data_and_scope():
    cutoff = "2026-09-30"
    first = _base_store().create_snapshot(cutoff)
    assert first.snapshot_id != ReconciliationStore().create_snapshot(cutoff).snapshot_id
    ids = {
        ReconciliationStore(first.orders, first.settlements, dataset_id=dataset, scope_id=scope)
        .create_snapshot(cutoff).snapshot_id
        for dataset, scope in [("A", "shop1"), ("B", "shop1"), ("A", "shop2")]
    }
    assert len(ids) == 3
    assert all("shop" not in value for value in ids)


def test_acc313_same_cutoff_reuses_snapshot_and_is_immutable():
    store = _base_store()
    first = store.create_snapshot("2026-09-30")
    again = store.create_snapshot("2026-09-30")
    assert first.snapshot_id == again.snapshot_id
    assert first is again
    assert len(again.settlements) == 1
    assert store.snapshot_count == 1

    before = reconcile_snapshot(first)
    before_payload = before.to_dict()

    # 取数后追加 2 条调整记录
    store.append_settlement(
        SettlementDetail(
            "ADJ-1",
            order_no="O1",
            transaction_type="调整",
            currency="USD",
            period="2026-09",
            amount="25",
            sign_semantics="收",
            rate_version="fee-v1",
        )
    )
    store.append_settlement(
        SettlementDetail(
            "ADJ-2",
            order_no="O1",
            transaction_type="调整",
            currency="USD",
            period="2026-09",
            amount="15",
            sign_semantics="扣",
            rate_version="fee-v1",
        )
    )

    # 同一截点再创建仍返回原快照，且旧快照内容未被追加污染
    same_after_append = store.create_snapshot("2026-09-30")
    assert same_after_append is first
    assert [item.record_id for item in first.settlements] == ["SET-1"]
    assert reconcile_snapshot(first).to_dict() == before_payload


def test_acc313_new_cutoff_includes_two_adjustments_with_new_snapshot_id():
    store = _base_store()
    old_snapshot = store.create_snapshot("2026-09-30")
    old_result = reconcile_snapshot(old_snapshot)

    store.append_settlement(
        SettlementDetail(
            "ADJ-1",
            order_no="O1",
            transaction_type="调整",
            currency="USD",
            period="2026-09",
            amount="25",
            sign_semantics="收",
            rate_version="fee-v1",
        )
    )
    store.append_settlement(
        SettlementDetail(
            "ADJ-2",
            order_no="O1",
            transaction_type="调整",
            currency="USD",
            period="2026-09",
            amount="15",
            sign_semantics="扣",
            rate_version="fee-v1",
        )
    )

    new_snapshot = store.create_snapshot("2026-10-01")
    assert new_snapshot.snapshot_id != old_snapshot.snapshot_id
    assert {item.record_id for item in new_snapshot.settlements} == {
        "SET-1",
        "ADJ-1",
        "ADJ-2",
    }

    new_result = reconcile_snapshot(new_snapshot)
    assert new_result.snapshot_id == new_snapshot.snapshot_id
    assert new_result.snapshot_id != old_result.snapshot_id
    new_unmatched = {item.record_id for item in new_result.unmatched}
    assert {"ADJ-1", "ADJ-2"} <= new_unmatched
    # 旧截点结果仍不含两条调整
    assert not {"ADJ-1", "ADJ-2"} & {
        item.record_id for item in old_result.unmatched
    }
    assert len(new_result.matched) == len(old_result.matched) == 1
