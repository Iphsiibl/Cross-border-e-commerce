"""T-310 核算有效在途数量的自动化测试（FR-021，ACC-207、ACC-208、ACC-232、ACC-233）。

依据：specs/assets/FR-021.yaml、specs/index.yaml T-310、
S-001 §8.2.3 FR-021（L1180-1198）、§14.1.2（L3132，货件字段）、
docs/requirements/open-questions.md 的 Q-025（D-003，目标到仓日为外部输入）、
Q-042（D-005，V1.0 离线口径与合成夹具）。

业务口径（FR-021 rules）：
- 输入货件明细列表（shipment_id、sku、scope、qty、eta_available、confirmed）与目标到仓日；
  qty 语义为同一 SKU、同一补货范围内尚未计入现货的剩余数量。
- 仅使用同 SKU、同补货范围的剩余数量，按货件号去重；
  重复编号数量、确认状态或预计可售日冲突时停止并说明（L1196）。
- 仅抵扣 confirmed=true 且预计可售日不晚于目标到仓日的货件（L1197-1198）；
  预计可售日等于目标到仓日仍可抵扣。
- 仅有在途汇总、缺乏货件明细时不得抵扣，也不得当作已核实的空列表。
- 在途列表为空时有效在途为 0。只读计算，无副作用。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from datetime import datetime
from threading import Barrier

import pytest

from supply.transit import (
    Shipment,
    ShipmentConflictError,
    TransitInputError,
    compute_effective_transit,
)

SKU = "SKU-001"
SCOPE = "US-FC"
TARGET = date(2026, 9, 26)


def shipment(
    shipment_id: str,
    *,
    qty: int,
    eta: date,
    confirmed: bool,
    sku: str = SKU,
    scope: str = SCOPE,
) -> Shipment:
    """按默认 SKU 与补货范围构造一条货件明细。"""
    return Shipment(
        shipment_id=shipment_id,
        sku=sku,
        scope=scope,
        qty=qty,
        eta_available=eta,
        confirmed=confirmed,
    )


# ---------------------------------------------------------------------------
# ACC-207 主断言：混合样例去重后返回 100
# ---------------------------------------------------------------------------


def test_acc207_mixed_sample_returns_100():
    """四条货件：S1 100 已确认早于目标日、S2 50 已确认晚于目标日、
    S3 30 未确认早于目标日、S1 完全相同重复行，去重后仅 S1 计入，返回 100。"""
    rows = [
        shipment("S1", qty=100, eta=date(2026, 9, 20), confirmed=True),
        shipment("S2", qty=50, eta=date(2026, 10, 5), confirmed=True),
        shipment("S3", qty=30, eta=date(2026, 9, 20), confirmed=False),
        shipment("S1", qty=100, eta=date(2026, 9, 20), confirmed=True),
    ]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 100


def test_acc207_dedup_ignores_extra_duplicate_row():
    """重复 S1 行不得二次累计：去掉重复行结果不变，仍是 100。"""
    rows = [
        shipment("S1", qty=100, eta=date(2026, 9, 20), confirmed=True),
        shipment("S2", qty=50, eta=date(2026, 10, 5), confirmed=True),
        shipment("S3", qty=30, eta=date(2026, 9, 20), confirmed=False),
    ]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 100


# ---------------------------------------------------------------------------
# ACC-208 主断言：等日计入与空列表返回 0
# ---------------------------------------------------------------------------


def test_acc208_eta_equal_to_target_day_still_counts():
    """预计可售日等于目标到仓日 2026-09-26 的已确认货件仍计入。"""
    rows = [shipment("S9", qty=40, eta=TARGET, confirmed=True)]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 40


def test_acc208_empty_list_returns_zero():
    """在途列表为空时有效在途为 0。"""
    assert compute_effective_transit([], TARGET, sku=SKU, scope=SCOPE) == 0


def test_acc208_eta_one_day_after_target_excluded():
    """预计可售日比目标到仓日仅晚一天即不得抵扣（不晚于才计入的边界）。"""
    rows = [shipment("S9", qty=40, eta=date(2026, 9, 27), confirmed=True)]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 0


# ---------------------------------------------------------------------------
# ACC-232 主断言：V1.0 夹具按序抵扣 12、8、0、0、0，共 20
# ---------------------------------------------------------------------------


def test_acc232_v10_fixture_deducts_20():
    """目标日 2026-09-26：S1 余 12（09-24 可售）、S2 余 8（09-26 可售）、
    S3 余 30（09-27 可售）、S4 余 15（09-23 可售但未确认）、
    另有一条完全相同的 S1。按序抵扣 12、8、0、0、0，共 20。"""
    rows = [
        shipment("S1", qty=12, eta=date(2026, 9, 24), confirmed=True),
        shipment("S2", qty=8, eta=TARGET, confirmed=True),
        shipment("S3", qty=30, eta=date(2026, 9, 27), confirmed=True),
        shipment("S4", qty=15, eta=date(2026, 9, 23), confirmed=False),
        shipment("S1", qty=12, eta=date(2026, 9, 24), confirmed=True),
    ]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 20


def test_acc232_qty_is_remaining_not_yet_counted_in_on_hand():
    """qty 语义为尚未计入现货的剩余数量：输入剩余多少只抵扣多少，
    已计入现货的部分由调用方在传入前剔除，不再重复抵扣（FR-021 L1196）。"""
    rows = [shipment("S1", qty=12, eta=date(2026, 9, 24), confirmed=True)]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 12


# ---------------------------------------------------------------------------
# ACC-233 主断言：冲突停止、汇总不得当空列表、其他 SKU 与范围不抵扣
# ---------------------------------------------------------------------------


def test_acc233_quantity_conflict_on_duplicate_stops():
    """重复 S1 数量改为 13（与首行 12 冲突）时停止并报告编号冲突。"""
    rows = [
        shipment("S1", qty=12, eta=date(2026, 9, 24), confirmed=True),
        shipment("S2", qty=8, eta=TARGET, confirmed=True),
        shipment("S1", qty=13, eta=date(2026, 9, 24), confirmed=True),
    ]
    with pytest.raises(ShipmentConflictError) as excinfo:
        compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE)
    assert "S1" in str(excinfo.value)


def test_acc233_confirmed_conflict_on_duplicate_stops():
    """重复 S1 确认状态改为否（与首行已确认冲突）时停止并报告编号冲突。"""
    rows = [
        shipment("S1", qty=12, eta=date(2026, 9, 24), confirmed=True),
        shipment("S1", qty=12, eta=date(2026, 9, 24), confirmed=False),
    ]
    with pytest.raises(ShipmentConflictError) as excinfo:
        compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE)
    assert "S1" in str(excinfo.value)


def test_acc233_aggregate_without_line_details_is_rejected():
    """只有汇总值而未提供必要明细时不得抵扣，也不得当作已核实的空列表：
    None、汇总字典、纯数字均须报错而非返回 0。"""
    for bad_input in (None, {"transit_total": 20}, 20):
        with pytest.raises(TransitInputError):
            compute_effective_transit(bad_input, TARGET, sku=SKU, scope=SCOPE)


def test_acc233_other_sku_and_other_scope_not_deducted():
    """其他 SKU 与其他补货范围的已确认货件均不抵扣。"""
    rows = [
        shipment("S1", qty=10, eta=date(2026, 9, 24), confirmed=True),
        shipment("SX", qty=5, eta=date(2026, 9, 24), confirmed=True, sku="SKU-999"),
        shipment("SY", qty=7, eta=date(2026, 9, 24), confirmed=True, scope="EU-FC"),
    ]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 10


# ---------------------------------------------------------------------------
# 正常、失败与边界补充
# ---------------------------------------------------------------------------


def test_normal_zero_qty_row_counts_zero():
    """数量为零的已确认货件计入 0，不报错。"""
    rows = [shipment("S0", qty=0, eta=date(2026, 9, 24), confirmed=True)]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 0


def test_normal_identical_duplicate_of_unconfirmed_row_is_not_conflict():
    """未确认货件的完全相同重复行按去重处理，不冲突且不计入。"""
    rows = [
        shipment("S3", qty=30, eta=date(2026, 9, 24), confirmed=False),
        shipment("S3", qty=30, eta=date(2026, 9, 24), confirmed=False),
    ]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 0


def test_invalid_rows_are_rejected():
    """非法字段：负数量、布尔数量、非布尔确认状态、空货件号、非法日期、
    列表混入非货件对象，均须报输入错误而非静默计入。"""
    valid = shipment("S1", qty=1, eta=date(2026, 9, 24), confirmed=True)
    with pytest.raises(TransitInputError):
        compute_effective_transit([valid, shipment("S2", qty=-1, eta=date(2026, 9, 24), confirmed=True)], TARGET, sku=SKU, scope=SCOPE)
    with pytest.raises(TransitInputError):
        compute_effective_transit([shipment("S1", qty=True, eta=date(2026, 9, 24), confirmed=True)], TARGET, sku=SKU, scope=SCOPE)
    with pytest.raises(TransitInputError):
        compute_effective_transit([shipment("S1", qty=1, eta=date(2026, 9, 24), confirmed=1)], TARGET, sku=SKU, scope=SCOPE)
    with pytest.raises(TransitInputError):
        compute_effective_transit([shipment("", qty=1, eta=date(2026, 9, 24), confirmed=True)], TARGET, sku=SKU, scope=SCOPE)
    with pytest.raises(TransitInputError):
        compute_effective_transit([shipment("S1", qty=1, eta="2026-09-24", confirmed=True)], TARGET, sku=SKU, scope=SCOPE)
    with pytest.raises(TransitInputError):
        compute_effective_transit([valid, {"shipment_id": "S2"}], TARGET, sku=SKU, scope=SCOPE)


def test_invalid_target_date_is_rejected():
    """目标到仓日缺失或类型非法时报输入错误；datetime 不是合法的到仓日类型。"""
    rows = [shipment("S1", qty=1, eta=date(2026, 9, 24), confirmed=True)]
    with pytest.raises(TransitInputError):
        compute_effective_transit(rows, None, sku=SKU, scope=SCOPE)
    with pytest.raises(TransitInputError):
        compute_effective_transit(rows, "2026-09-26", sku=SKU, scope=SCOPE)
    with pytest.raises(TransitInputError):
        compute_effective_transit(rows, datetime(2026, 9, 26, 12, 0, 0), sku=SKU, scope=SCOPE)


def test_concurrent_calls_are_consistent_and_read_only():
    """并发只读：多线程同时计算同一输入结果一致，且输入列表未被修改
    （FR-021：并发与副作用为只读计算）。"""
    rows = [
        shipment("S1", qty=12, eta=date(2026, 9, 24), confirmed=True),
        shipment("S2", qty=8, eta=TARGET, confirmed=True),
        shipment("S3", qty=30, eta=date(2026, 9, 27), confirmed=True),
        shipment("S4", qty=15, eta=date(2026, 9, 23), confirmed=False),
        shipment("S1", qty=12, eta=date(2026, 9, 24), confirmed=True),
    ]
    snapshot = list(rows)
    worker_count = 5
    barrier = Barrier(worker_count)

    def run() -> int:
        barrier.wait()
        return compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE)

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        results = list(pool.map(lambda _: run(), range(worker_count)))

    assert results == [20] * worker_count
    assert rows == snapshot


@pytest.mark.parametrize("call", [
    lambda: compute_effective_transit([{"token": "TEST_SECRET"}], TARGET, sku=SKU, scope=SCOPE),
    lambda: Shipment("S1", SKU, SCOPE, "TEST_SECRET", TARGET, True),
    lambda: Shipment("S1", SKU, SCOPE, 1, "TEST_SECRET", True),
    lambda: Shipment("S1", SKU, SCOPE, 1, TARGET, "TEST_SECRET"),
    lambda: compute_effective_transit([], "TEST_SECRET", sku=SKU, scope=SCOPE),
])
def test_invalid_transit_data_is_redacted(call):
    with pytest.raises(TransitInputError) as exc:
        call()
    assert "TEST_SECRET" not in str(exc.value)


def test_conflicting_id_cannot_inject_multiline_diagnostics():
    rows = [Shipment("S1\nTEST_SECRET", SKU, SCOPE, q, TARGET, True) for q in (1, 2)]
    with pytest.raises(ShipmentConflictError) as exc:
        compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE)
    assert "TEST_SECRET" not in str(exc.value)
    assert "冲突" in str(exc.value)


@pytest.mark.parametrize("days", [(24, 27), (27, 24), (23, 24)])
def test_acc234_conflicting_available_dates_stop_before_deduction(days):
    rows = [shipment("S1", qty=12, eta=date(2026, 9, day), confirmed=True)
            for day in days]
    with pytest.raises(ShipmentConflictError) as exc:
        compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE)
    message = str(exc.value)
    assert "S1" in message and "预计可售日" in message and "冲突" in message
    assert all(row.eta_available.isoformat() in message for row in rows)


@pytest.mark.parametrize("identifier", [
    "token=TEST_SECRET", "Bearer TEST_SECRET", "api_key:TEST_SECRET",
    "https://example.test/?secret=TEST_SECRET", "Token=TEST_SECRET",
])
def test_conflict_does_not_expose_credential_text(identifier):
    rows = [shipment(identifier, qty=12, eta=date(2026, 9, d), confirmed=True)
            for d in (24, 27)]
    with pytest.raises(ShipmentConflictError) as exc:
        compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE)
    assert "TEST_SECRET" not in str(exc.value)
    assert "预计可售日" in str(exc.value)
    assert compute_effective_transit(rows[:1], TARGET, sku=SKU, scope=SCOPE) == 12


@pytest.mark.parametrize("field", ["shipment_id", "sku", "scope"])
@pytest.mark.parametrize("invalid", ["", "   ", "\t\n", "\u3000", None, 123])
def test_shipment_rejects_missing_identifiers(field, invalid):
    identifiers = dict(shipment_id="S1", sku=SKU, scope=SCOPE)
    identifiers[field] = invalid
    with pytest.raises(TransitInputError, match=field):
        Shipment(**identifiers, qty=5, eta_available=TARGET, confirmed=True)


@pytest.mark.parametrize("field", ["sku", "scope"])
@pytest.mark.parametrize("invalid", ["", "   ", "\t\n", "\u3000", None, 123])
def test_invalid_query_never_returns_verified_zero(field, invalid):
    query = dict(sku=SKU, scope=SCOPE)
    query[field] = invalid
    row = shipment("S1", qty=5, eta=TARGET, confirmed=True)
    for rows in ([], [row]):
        with pytest.raises(TransitInputError, match=field):
            compute_effective_transit(rows, TARGET, **query)


def test_identifier_validation_preserves_exact_comparison():
    rows = [shipment(key, qty=5, eta=TARGET, confirmed=True) for key in ("S1", " S1 ")]
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE) == 10
    assert compute_effective_transit(rows, TARGET, sku=" " + SKU, scope=SCOPE) == 0
    assert compute_effective_transit(rows, TARGET, sku=SKU, scope=SCOPE + " ") == 0
    assert compute_effective_transit([], TARGET, sku=SKU, scope=SCOPE) == 0
