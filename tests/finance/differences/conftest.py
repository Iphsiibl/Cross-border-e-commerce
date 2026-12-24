"""为 finance.differences 测试注入 src 路径，并提供订单 / 结算 / 差异表夹具。"""

import sys
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from finance.match import (  # noqa: E402
    OrderDetail,
    ReconciliationStore,
    SettlementDetail,
    reconcile_snapshot,
)


def _key(order_no, transaction_type, currency, period):
    return {
        "order_no": order_no,
        "transaction_type": transaction_type,
        "currency": currency,
        "period": period,
    }


@pytest.fixture
def make_order():
    def _make(
        record_id,
        order_no="O1",
        transaction_type="结算",
        currency="USD",
        period="2026-09",
        expected_amount="100",
        rate_version="fee-v1",
        detail_id=None,
        rate_evidence=None,
    ):
        return OrderDetail(
            record_id,
            detail_id=detail_id,
            expected_amount=expected_amount,
            rate_version=rate_version,
            rate_evidence=rate_evidence,
            **_key(order_no, transaction_type, currency, period),
        )

    return _make


@pytest.fixture
def make_settlement():
    def _make(
        record_id,
        order_no="O1",
        transaction_type="结算",
        currency="USD",
        period="2026-09",
        amount="100",
        sign_semantics="收",
        rate_version="fee-v1",
        detail_id=None,
        rate_evidence=None,
    ):
        return SettlementDetail(
            record_id,
            detail_id=detail_id,
            amount=amount,
            sign_semantics=sign_semantics,
            rate_version=rate_version,
            rate_evidence=rate_evidence,
            **_key(order_no, transaction_type, currency, period),
        )

    return _make


@pytest.fixture
def first_batch_store():
    """与 T-104 ACC-031 相同的首批样例：O1 两次结算、O2 一次退款，含缺匹配键与无订单结算。"""
    orders = [
        OrderDetail(
            "ORD-1-S1",
            detail_id="S1",
            expected_amount="600",
            rate_version="fee-2026.09",
            **_key("O1", "结算", "USD", "2026-09"),
        ),
        OrderDetail(
            "ORD-1-S2",
            detail_id="S2",
            expected_amount="300",
            rate_version="fee-2026.09",
            **_key("O1", "结算", "USD", "2026-09"),
        ),
        OrderDetail(
            "ORD-2-R1",
            expected_amount="-100",
            **_key("O2", "退款", "USD", "2026-09"),
        ),
    ]
    settlements = [
        SettlementDetail(
            "SET-1-S1",
            detail_id="S1",
            amount="600",
            sign_semantics="收",
            rate_version="fee-2026.09",
            **_key("O1", "结算", "USD", "2026-09"),
        ),
        SettlementDetail(
            "SET-1-S2",
            detail_id="S2",
            amount="280",
            sign_semantics="收",
            rate_version="fee-2026.09",
            **_key("O1", "结算", "USD", "2026-09"),
        ),
        SettlementDetail(
            "SET-2-R1",
            amount="115",
            sign_semantics="扣",
            **_key("O2", "退款", "USD", "2026-09"),
        ),
        SettlementDetail(
            "SET-X",
            amount="50",
            sign_semantics="收",
            rate_version="fee-2026.09",
            **_key("O3", "结算", None, "2026-09"),
        ),
        SettlementDetail(
            "SET-NO-ORDER",
            amount="10",
            sign_semantics="收",
            rate_version="fee-2026.09",
            **_key("O9", "结算", "USD", "2026-09"),
        ),
    ]
    return ReconciliationStore(orders, settlements)


@pytest.fixture
def first_batch(first_batch_store):
    """返回 (snapshot, reconciliation_result)，供差异表用例复用。"""
    snapshot = first_batch_store.create_snapshot("2026-09-30")
    return snapshot, reconcile_snapshot(snapshot)


@pytest.fixture
def build_scenario():
    """按订单 / 结算列表构建快照、对账结果与差异表。"""

    def _build(orders, settlements, *, cutoff="2026-09-30", metadata=(), missing_costs=None):
        from finance.differences import build_difference_table

        store = ReconciliationStore(orders, settlements)
        snapshot = store.create_snapshot(cutoff)
        result = reconcile_snapshot(snapshot)
        table = build_difference_table(
            result,
            snapshot,
            metadata=metadata,
            missing_costs=missing_costs,
        )
        return snapshot, result, table

    return _build
