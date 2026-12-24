"""FR-048 边界：匹配键缺失、复合键隔离、行膨胀不重复计费、金额契约与确定性。"""

from decimal import Decimal
from dataclasses import replace

import pytest

from finance.match import (
    OrderDetail,
    ReconciliationSnapshot,
    ReconciliationStore,
    SettlementDetail,
    reconcile_snapshot,
)


def _order(record_id, order_no="O1", transaction_type="结算", currency="USD", period="2026-09", amount="100"):
    return OrderDetail(
        record_id,
        order_no=order_no,
        transaction_type=transaction_type,
        currency=currency,
        period=period,
        expected_amount=amount,
        rate_version="fee-v1",
    )


def _settlement(
    record_id,
    order_no="O1",
    transaction_type="结算",
    currency="USD",
    period="2026-09",
    amount="100",
    semantics="收",
):
    return SettlementDetail(
        record_id,
        order_no=order_no,
        transaction_type=transaction_type,
        currency=currency,
        period=period,
        amount=amount,
        sign_semantics=semantics,
        rate_version="fee-v1",
    )


def test_missing_any_key_field_is_unmatched_with_reasons():
    store = ReconciliationStore(
        orders=[
            _order("ORD-BAD", order_no=None, transaction_type="", currency="  ", period=None)
        ],
        settlements=[
            _settlement(
                "SET-BAD", order_no="", transaction_type=None, currency=None, period=" "
            )
        ],
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.status == "reconciled"
    assert result.matched == ()
    assert result.differences == ()
    unmatched = {item.record_id: item for item in result.unmatched}
    assert set(unmatched) == {"ORD-BAD", "SET-BAD"}
    for field in ("order_no", "transaction_type", "currency", "period"):
        assert field in "".join(unmatched["ORD-BAD"].reasons)
        assert field in "".join(unmatched["SET-BAD"].reasons)
    assert unmatched["ORD-BAD"].side == "order"
    assert unmatched["SET-BAD"].side == "settlement"


def test_same_order_no_different_key_parts_do_not_match():
    store = ReconciliationStore(
        orders=[
            _order("ORD-1", currency="USD", period="2026-09", transaction_type="结算"),
            _order("ORD-2", currency="USD", period="2026-10", transaction_type="结算"),
            _order("ORD-3", currency="USD", period="2026-09", transaction_type="退款", amount="-100"),
        ],
        settlements=[
            _settlement("SET-1", currency="CNY", period="2026-09", transaction_type="结算"),
            _settlement("SET-2", currency="USD", period="2026-11", transaction_type="结算"),
        ],
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.matched == ()
    assert result.differences == ()
    assert {item.record_id for item in result.unmatched} == {
        "ORD-1",
        "ORD-2",
        "ORD-3",
        "SET-1",
        "SET-2",
    }
    reasons = {item.record_id: "".join(item.reasons) for item in result.unmatched}
    assert "未找到匹配的订单明细" in reasons["SET-1"]
    assert "未找到匹配的订单明细" in reasons["SET-2"]
    assert "未找到匹配的结算明细" in reasons["ORD-1"]
    assert "未找到匹配的结算明细" in reasons["ORD-2"]
    assert "未找到匹配的结算明细" in reasons["ORD-3"]


def test_q075_ambiguous_group_cannot_be_paired_by_record_id():
    store = ReconciliationStore(
        [_order("O1"), _order("O2")], [_settlement("S1"), _settlement("S2")]
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.matched == result.differences == ()
    assert len(result.unmatched) == 4
    assert all("明细标识" in item.reasons[0] for item in result.unmatched)


def test_q075_duplicate_detail_id_is_ambiguous():
    orders = [replace(_order(key), detail_id="A") for key in ("O1", "O2")]
    settlement = replace(_settlement("S1"), detail_id="A")
    result = reconcile_snapshot(ReconciliationStore(orders, [settlement]).create_snapshot("2026-09-30"))
    assert result.matched == ()
    assert len(result.unmatched) == 3
    assert all("重复" in item.reasons[0] for item in result.unmatched)


@pytest.mark.parametrize("left, right, evidence, selected", [
    ("v1", "v2", "ref", None),
    ("v1", None, None, None),
    (None, "v2", None, None),
    ("v1", None, "ref", "v1"),
    (None, "v2", "ref", "v2"),
])
def test_q077_rate_evidence_and_conflicts(left, right, evidence, selected):
    order = replace(_order("O1"), rate_version=left, rate_evidence=evidence)
    settlement = replace(_settlement("S1", amount="90"), rate_version=right, rate_evidence=evidence)
    result = reconcile_snapshot(ReconciliationStore([order], [settlement]).create_snapshot("2026-09-30"))
    row = result.differences[0]
    assert row.rate_version == selected
    assert row.mark == ("待核对" if selected is None else None)
    assert row.to_dict()["order_rate_version"] == left
    assert row.to_dict()["settlement_rate_version"] == right
    assert result.matched[0].pending_review == (selected is None)


def test_q077_double_zero_is_only_a_match():
    store = ReconciliationStore([_order("O1", amount="0")], [_settlement("S1", amount="0")])
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert len(result.matched) == 1
    assert result.differences == ()


def test_row_expansion_matches_detail_once_and_does_not_double_count():
    store = ReconciliationStore(
        orders=[replace(_order("ORD-1", amount="600"), detail_id="D1")],
        settlements=[
            replace(_settlement("SET-1", amount="300"), detail_id="D1"),
            replace(_settlement("SET-2", amount="250"), detail_id="D2"),
        ],
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.row_expansion_flag is True
    assert len(result.matched) == 1
    assert len(result.differences) == 1
    assert result.differences[0].settlement_record_id == "SET-1"
    assert result.differences[0].expected == Decimal("600")
    assert result.differences[0].actual == Decimal("300")
    assert result.differences[0].difference == Decimal("-300")
    unmatched = {item.record_id: item for item in result.unmatched}
    assert set(unmatched) == {"SET-2"}
    assert "行膨胀" in "".join(unmatched["SET-2"].reasons)
    # 预期 600 只被使用一次，不因重复结算记录重复计费
    assert sum(item.expected for item in result.matched) == Decimal("600")


def test_two_by_two_duplicate_key_pairs_once_each_without_cross_product():
    store = ReconciliationStore(
        orders=[
            replace(_order("ORD-1", amount="300"), detail_id="D1"),
            replace(_order("ORD-2", amount="250"), detail_id="D2"),
        ],
        settlements=[
            replace(_settlement("SET-2", amount="300"), detail_id="D1"),
            replace(_settlement("SET-1", amount="250"), detail_id="D2"),
        ],
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.row_expansion_flag is True
    # 2 条预期 × 2 条结算只逐条配对 2 次，不产生 4 个交叉组合重复计费。
    assert len(result.matched) == 2
    assert {(item.order_record_id, item.settlement_record_id) for item in result.matched} == {
        ("ORD-1", "SET-2"),
        ("ORD-2", "SET-1"),
    }
    assert sum(item.expected for item in result.matched) == Decimal("550")
    assert sum(item.actual for item in result.matched) == Decimal("550")
    assert result.unmatched == ()


def test_extra_order_detail_is_unmatched_without_guessing():
    store = ReconciliationStore(
        orders=[
            replace(_order("ORD-1", amount="300"), detail_id="D1"),
            replace(_order("ORD-2", amount="250"), detail_id="D2"),
        ],
        settlements=[replace(_settlement("SET-1", amount="300"), detail_id="D1")],
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.row_expansion_flag is True
    assert len(result.matched) == 1
    unmatched = {item.record_id: item for item in result.unmatched}
    assert set(unmatched) == {"ORD-2"}
    assert unmatched["ORD-2"].side == "order"
    assert "行膨胀" in "".join(unmatched["ORD-2"].reasons)


def test_money_contract_int_is_cents_and_float_or_bad_text_rejected():
    store = ReconciliationStore(
        orders=[_order("ORD-1", amount=60000)],
        settlements=[_settlement("SET-1", amount=60000)],
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.differences == ()
    assert result.matched[0].expected == Decimal("600.00")
    assert result.matched[0].actual == Decimal("600.00")
    assert result.matched[0].difference == Decimal("0.00")

    with pytest.raises(ValueError):
        _order("ORD-F", amount=600.0)
    with pytest.raises(ValueError):
        _order("ORD-T", amount="abc")
    with pytest.raises(ValueError):
        _settlement("SET-NEG", amount="-100")
    with pytest.raises(ValueError):
        _order("", amount="10")


def test_blank_rate_version_is_treated_as_missing_and_marked_pending():
    store = ReconciliationStore(
        orders=[
            OrderDetail(
                "ORD-1",
                order_no="O1",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                expected_amount="100",
                rate_version=None,
            )
        ],
        settlements=[
            SettlementDetail(
                "SET-1",
                order_no="O1",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                amount="90",
                sign_semantics="收",
                rate_version="   ",
            )
        ],
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    row = result.differences[0]
    assert row.rate_version is None
    assert row.pending_review is True
    assert row.mark == "待核对"


def test_matched_and_difference_money_fields_are_identical_at_half_cent():
    store = ReconciliationStore([_order("A", amount="10.005")], [_settlement("B", amount="10")])
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    for row in (result.matched[0], result.differences[0]):
        data = row.to_dict()
        assert (data["expected"], data["expected_cents"]) == ("10.01", 1001)
        assert (data["actual"], data["actual_cents"]) == ("10.00", 1000)
        assert (data["difference"], data["difference_cents"]) == ("-0.01", -1)


def test_resolution_is_deterministic_across_input_order():
    orders = [
        _order("ORD-A", order_no="O1", amount="600"),
        _order("ORD-B", order_no="O1", amount="300"),
    ]
    settlements = [
        _settlement("SET-A", order_no="O1", amount="590"),
        _settlement("SET-B", order_no="O1", amount="280"),
    ]
    forward = reconcile_snapshot(
        ReconciliationStore(orders, settlements).create_snapshot("2026-09-30")
    )
    backward = reconcile_snapshot(
        ReconciliationStore(list(reversed(orders)), list(reversed(settlements)))
        .create_snapshot("2026-09-30")
    )
    assert forward.to_dict() == backward.to_dict()


def test_snapshot_rejects_blank_cutoff_and_wrong_types():
    store = ReconciliationStore()
    for cutoff in ("", "   ", None):
        with pytest.raises(ValueError):
            store.create_snapshot(cutoff)
    with pytest.raises(TypeError):
        store.append_order("not-a-record")
    with pytest.raises(TypeError):
        store.append_settlement("not-a-record")
    snapshot = ReconciliationSnapshot(
        snapshot_id="snap:x", cutoff="2026-09-30", orders=(), settlements=()
    )
    result = reconcile_snapshot(snapshot)
    assert result.status == "reconciled"
    assert result.matched == ()
    assert result.unmatched == ()
    assert result.differences == ()
    assert result.row_expansion_flag is False
