"""ACC-314：缺金额符号语义时停止对账；提供后按符号语义计算差额。

验收原文（specs/assets/FR-048.yaml）：
结算明细中 sign_semantics 未提供时，对账停止并提示需确认金额符号语义；
提供后比较结果按符号语义计算差额。
"""

from decimal import Decimal

import pytest

from finance.match import (
    OrderDetail,
    ReconciliationStore,
    SettlementDetail,
    reconcile_snapshot,
)


def _store_with_semantics(semantics):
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
                amount="620",
                sign_semantics=semantics,
                rate_version="fee-v1",
            )
        ],
    )


@pytest.mark.parametrize("semantics", [None, "", "   "])
def test_acc314_missing_sign_semantics_stops_reconciliation(semantics):
    snapshot = _store_with_semantics(semantics).create_snapshot("2026-09-30")
    result = reconcile_snapshot(snapshot)
    assert result.status == "stopped"
    assert any("金额符号语义" in reason for reason in result.stop_reasons)
    assert "sign_semantics" in result.required_items
    assert result.matched == ()
    assert result.differences == ()
    assert result.unmatched == ()
    assert result.row_expansion_flag is False
    payload = result.to_dict()
    assert payload["status"] == "stopped"
    assert payload["required_items"] == ["sign_semantics"]
    assert any("金额符号语义" in reason for reason in payload["stop_reasons"])


@pytest.mark.parametrize("semantics", [(None, "未知"), ("未知", None)])
def test_missing_sign_always_stops_even_with_another_invalid_row(semantics):
    store = ReconciliationStore(settlements=[
        SettlementDetail(f"S{i}", "O1", "结算", "USD", "2026-09", "10", sign)
        for i, sign in enumerate(semantics)
    ])
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.status == "stopped" and result.required_items == ("sign_semantics",)
    assert not result.matched and not result.differences
    reasons = "".join(result.stop_reasons)
    assert "S0" in reasons and "S1" in reasons and "未提供" in reasons and "无效" in reasons


def test_acc314_missing_on_one_record_stops_whole_reconciliation():
    store = ReconciliationStore(
        orders=[
            OrderDetail(
                "ORD-1",
                order_no="O1",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                expected_amount="100",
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
                amount="100",
                sign_semantics="收",
                rate_version="fee-v1",
            ),
            SettlementDetail(
                "SET-2",
                order_no="O2",
                transaction_type="结算",
                currency="USD",
                period="2026-09",
                amount="100",
                sign_semantics=None,
                rate_version="fee-v1",
            ),
        ],
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.status == "stopped"
    assert result.matched == ()
    assert result.differences == ()
    assert "SET-2" in "".join(result.stop_reasons)


def test_acc314_receipt_semantics_keeps_amount_positive():
    snapshot = _store_with_semantics("收").create_snapshot("2026-09-30")
    result = reconcile_snapshot(snapshot)
    assert result.status == "reconciled"
    row = result.differences[0]
    assert row.expected == Decimal("600")
    assert row.actual == Decimal("620")
    assert row.difference == Decimal("20")


def test_acc314_deduction_semantics_negates_amount_for_difference():
    snapshot = _store_with_semantics("扣").create_snapshot("2026-09-30")
    result = reconcile_snapshot(snapshot)
    assert result.status == "reconciled"
    row = result.differences[0]
    assert row.expected == Decimal("600")
    # 结算金额大小 620 按「扣」语义记为 −620
    assert row.actual == Decimal("-620")
    assert row.difference == Decimal("-1220")


def test_acc314_refund_deduction_matches_negative_expected():
    store = ReconciliationStore(
        orders=[
            OrderDetail(
                "ORD-R1",
                order_no="O1",
                transaction_type="退款",
                currency="USD",
                period="2026-09",
                expected_amount="-115",
                rate_version="fee-v1",
            )
        ],
        settlements=[
            SettlementDetail(
                "SET-R1",
                order_no="O1",
                transaction_type="退款",
                currency="USD",
                period="2026-09",
                amount="115",
                sign_semantics="扣",
                rate_version="fee-v1",
            )
        ],
    )
    result = reconcile_snapshot(store.create_snapshot("2026-09-30"))
    assert result.status == "reconciled"
    assert result.differences == ()
    row = result.matched[0]
    assert row.actual == Decimal("-115")
    assert row.difference == Decimal("0")


def test_q076_positive_refund_expected_is_rejected():
    with pytest.raises(ValueError, match="退款"):
        OrderDetail("ORD-R", "O1", "退款", "USD", "2026-09", "100")


def test_q076_refund_shortfall_is_positive():
    store = ReconciliationStore(
        [OrderDetail("ORD-R", "O1", "退款", "USD", "2026-09", "-100")],
        [SettlementDetail("SET-R", "O1", "退款", "USD", "2026-09", "90", "扣")],
    )
    assert reconcile_snapshot(store.create_snapshot("2026-09-30")).differences[0].difference == 10


def test_acc314_invalid_sign_semantics_is_rejected():
    store = _store_with_semantics("借")
    with pytest.raises(ValueError, match="sign_semantics"):
        reconcile_snapshot(store.create_snapshot("2026-09-30"))
