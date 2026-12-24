"""ACC-312：订单 O1 有 2 条结算记录与 1 条退款记录时逐条比较，不做总额相减。

验收原文（specs/assets/FR-048.yaml）：
订单 O1 有 2 条结算记录与 1 条退款记录，输出 row_expansion_flag=true，
预期与实际按 3 条明细分别比较，不出现用结算总额直接减订单额的结果。
"""

from decimal import Decimal

from finance.match import OrderDetail, ReconciliationStore, SettlementDetail, reconcile_snapshot


def test_acc312_row_expansion_flags_o1_and_compares_three_details(o1_expansion_store):
    snapshot = o1_expansion_store.create_snapshot("2026-09-30")
    result = reconcile_snapshot(snapshot)

    assert result.status == "reconciled"
    assert result.row_expansion_flag is True
    assert len(result.row_expansion) == 1
    entry = result.row_expansion[0]
    assert entry.order_no == "O1"
    assert entry.order_count == 3
    assert entry.settlement_count == 3
    assert "行膨胀" in entry.note or "逐条" in entry.note

    assert len(result.matched) == 3
    assert len(result.differences) == 1
    assert result.differences[0].settlement_record_id == "SET-1-S2"

    rows = {row.settlement_record_id: row for row in result.matched}
    assert rows["SET-1-S1"].expected == Decimal("600")
    assert rows["SET-1-S1"].actual == Decimal("600")
    assert rows["SET-1-S1"].difference == Decimal("0")
    assert rows["SET-1-S2"].expected == Decimal("300")
    assert rows["SET-1-S2"].actual == Decimal("280")
    assert rows["SET-1-S2"].difference == Decimal("-20")
    assert rows["SET-1-R1"].expected == Decimal("-100")
    assert rows["SET-1-R1"].actual == Decimal("-100")
    assert rows["SET-1-R1"].difference == Decimal("0")

    # 订单合计预期 800，结算合计 780；逐条比较结果不得出现「总额相减」单行。
    assert not any(
        row.expected == Decimal("800") and row.actual == Decimal("780")
        for row in result.differences
    )
    assert sorted(row.actual for row in result.matched) == [
        Decimal("-100"),
        Decimal("280"),
        Decimal("600"),
    ]
    assert [item.settlement_record_id for item in result.matched] == [
        "SET-1-S1",
        "SET-1-S2",
        "SET-1-R1",
    ] or set(item.settlement_record_id for item in result.matched) == {
        "SET-1-S1",
        "SET-1-S2",
        "SET-1-R1",
    }


def test_acc312_single_line_order_is_not_flagged_as_expansion():
    store = ReconciliationStore(
        orders=[
            OrderDetail(
                "ORD-100",
                order_no="O100",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                expected_amount="100",
                rate_version="fee-v1",
            )
        ],
        settlements=[
            SettlementDetail(
                "SET-100",
                order_no="O100",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                amount="100",
                sign_semantics="收",
                rate_version="fee-v1",
            )
        ],
    )
    snapshot = store.create_snapshot("2026-09-30")
    result = reconcile_snapshot(snapshot)
    assert result.row_expansion_flag is False
    assert result.row_expansion == ()
    assert result.differences == ()
    assert result.matched[0].difference == Decimal("0")
