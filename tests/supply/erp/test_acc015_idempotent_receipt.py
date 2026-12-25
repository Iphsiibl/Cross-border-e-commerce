"""ACC-015：获批 PO 幂等写入模拟 ERP，返回唯一回执 PO-2026-0001。

依据：specs/assets/FR-028.yaml、FR-029.yaml、S-001 §8.2.10、§9.2.7、
§17 ACC-015；Q-005、Q-022、Q-026、Q-173、Q-174、Q-177；ADR-0004。
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from supply.approval import ApprovalState, LedgerActionType, LedgerOutcome
from supply.dedup import SubmitStatus
from supply.erp import (
    DEFAULT_CONFIRMED_MESSAGE,
    ErpOrderRecord,
    ErpReceipt,
    LocalSimulatedErp,
)
from supply.orders import PoStatus

from erp_support import (
    OBSERVATION,
    PLANNER,
    QTY,
    SCOPE,
    SKU,
    make_approved_single_po,
    build_stack,
    submit_draft,
)


def test_acc015_approved_po_write_returns_po_2026_0001_and_repeats_reuse_receipt():
    order_service, execution, erp = build_stack()
    draft, po = make_approved_single_po(order_service, execution, key="K1")

    assert po.po_id == "PO-2026-0001"
    assert po.status is PoStatus.PENDING_APPROVAL
    assert execution.control.get_approval(po.approval_id).state is ApprovalState.APPROVED
    assert erp.records == ()
    assert order_service.erp_writes == 0

    receipt1 = execution.execute(po.po_id, PLANNER)

    assert isinstance(receipt1, ErpReceipt)
    assert receipt1.po_id == "PO-2026-0001"
    assert receipt1.approval_id == po.approval_id
    assert receipt1.status == "confirmed"
    assert receipt1.message == DEFAULT_CONFIRMED_MESSAGE == "模拟 ERP 写入成功"
    assert isinstance(receipt1.erp_result, ErpOrderRecord)
    assert receipt1.erp_result.po_id == po.po_id
    assert receipt1.erp_result.po_no == "PO-2026-0001"
    assert receipt1.erp_result.idempotency_key == "K1"
    assert receipt1.erp_result.supplier_id == "SUP-B"
    assert receipt1.erp_result.qty == QTY

    view = execution.get(po.po_id, identity=PLANNER)
    assert view is not None
    assert view.status is PoStatus.CONFIRMED
    assert view.erp_receipt == receipt1
    assert order_service.get(po.po_id, identity=PLANNER).status is PoStatus.CONFIRMED
    assert order_service.erp_writes == 1
    assert len(erp.orders_for_key("K1")) == 1
    assert erp.write_calls == 1

    receipt2 = execution.execute(po.po_id, PLANNER)
    receipt3 = execution.execute(po.po_id, PLANNER)

    assert receipt2 == receipt1 == receipt3
    assert receipt2 is receipt1
    assert len(erp.orders_for_key("K1")) == 1
    assert erp.orders_for_key("K1")[0].po_no == "PO-2026-0001"
    assert erp.write_calls == 1
    assert order_service.erp_writes == 1

    rows = execution.control.records_for("K1")
    assert [row.action_type for row in rows] == [
        LedgerActionType.PO_CREATE.value,
        LedgerActionType.APPROVAL_SUBMIT.value,
        LedgerActionType.APPROVAL_APPROVE.value,
        LedgerActionType.ERP_WRITE.value,
        LedgerActionType.ERP_WRITE.value,
        LedgerActionType.ERP_WRITE.value,
    ]
    erp_rows = [row for row in rows if row.action_type == "erp_write"]
    assert [row.outcome for row in erp_rows] == [
        LedgerOutcome.EXECUTED.value,
        LedgerOutcome.DUPLICATE.value,
        LedgerOutcome.DUPLICATE.value,
    ]
    for row in erp_rows:
        assert row.object_ref == po.po_id
        assert row.approval_id == po.approval_id
        assert row.idempotency_key == "K1"
        assert row.policy_version == "supply_route_v1.0"
        assert row.risk_level is po.risk_level

    # 保留原键、草稿、PO 与回执的关联；写入成功后不释放采购意图（Q-053）。
    assert view.idempotency_key == draft.idempotency_key == "K1"
    assert view.draft_id == draft.draft_id
    assert view.erp_receipt.po_id == po.po_id
    assert execution.get_by_key("K1", identity=PLANNER).po_id == po.po_id
    assert order_service.release_intent(po.po_id, PLANNER).released is False
    blocked = order_service.submit_draft(
        PLANNER,
        idempotency_key="K2",
        quantity=QTY,
        sku=SKU,
        observation_date=OBSERVATION,
        scope=SCOPE,
    )
    assert blocked.status is SubmitStatus.DUPLICATE_INTENT


def test_acc015_simulated_erp_keyed_write_returns_same_po_for_same_key():
    erp = LocalSimulatedErp()
    first_order = SimpleNamespace(
        po_id="PO-2026-0001",
        approval_id="A-1",
        idempotency_key="K1",
        supplier_id="SUP-B",
        qty=240,
        total=Decimal("4800"),
    )
    same_key_order = SimpleNamespace(
        po_id="PO-2026-0002",
        approval_id="A-2",
        idempotency_key="K1",
        supplier_id="SUP-B",
        qty=240,
        total=Decimal("4800"),
    )

    first = erp.write_order(first_order)
    second = erp.write_order(same_key_order)

    assert first == second
    assert first.po_no == "PO-2026-0001"
    assert first.po_id == "PO-2026-0001"
    assert erp.count_for_key("K1") == 1
    assert len(erp.records) == 1
    assert erp.write_calls == 2


def test_q173_erp_receipt_defaults_align_with_t308():
    receipt = ErpReceipt(po_id="PO-2026-0001", approval_id="A-1")

    assert receipt.status == "confirmed"
    assert receipt.message == "模拟 ERP 写入成功"
    assert receipt.erp_result is None
