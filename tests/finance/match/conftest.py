"""为 finance.match 测试注入仓库 src 路径，并提供结算匹配样例夹具。"""

import sys
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from finance.match import OrderDetail, ReconciliationStore, SettlementDetail  # noqa: E402


def _key(order_no, transaction_type, currency, period):
    return {
        "order_no": order_no,
        "transaction_type": transaction_type,
        "currency": currency,
        "period": period,
    }


@pytest.fixture
def first_batch_store():
    """首批对账样例：O1 两次结算，O2 一次退款；另含缺匹配键与无订单的结算。"""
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
        # 退款预期按净额记为负，结算金额只记大小，方向由 sign_semantics 表示。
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
            # 缺费率版本，差异只标「待核对」。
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
def o1_expansion_store():
    """ACC-312：订单 O1 有 2 条结算记录与 1 条退款记录，两侧均有对应预期明细。"""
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
            "ORD-1-R1",
            expected_amount="-100",
            rate_version="fee-2026.09",
            **_key("O1", "退款", "USD", "2026-09"),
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
            "SET-1-R1",
            amount="100",
            sign_semantics="扣",
            rate_version="fee-2026.09",
            **_key("O1", "退款", "USD", "2026-09"),
        ),
    ]
    return ReconciliationStore(orders, settlements)
