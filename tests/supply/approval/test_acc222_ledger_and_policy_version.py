"""ACC-222：动作账本按时间顺序留痕、缺策略版本不写单、发布清单登记校验。

依据：specs/assets/FR-033.yaml、S-001 §8.2.15、§14.1.2、§12.1、
Q-007（policy_version 必填且由发布清单分配）、Q-014、Q-027（仅同进程内存）、
Q-054（沿用 supply_route_v1.0，阈值与审批矩阵共同登记，未登记禁止写入）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from datetime import datetime
from decimal import Decimal
from threading import Barrier
from types import MappingProxyType

import pytest

from supply.approval import (
    DEFAULT_RELEASE_MANIFEST,
    LEDGER_RESTART_NOTICE,
    ApprovalError,
    ApprovalState,
    ControlPlane,
    LedgerActionType,
    LedgerOutcome,
    PolicyVersionError,
)
from supply.policy import (
    POLICY_RELEASE,
    ActionIntent,
    ActionType,
    ApprovalNode,
    PolicyOutcome,
    PolicyRelease,
    RiskLevel,
    decide_action_policy,
)
from supply.route import LOW_TIER_MAX_CNY, MIDDLE_TIER_MAX_CNY

from approval_support import execution_registry
from approval_support import PLANNER, PM_ALICE, SimulatedErp, standard_pool, stepping_clock

PURCHASE_MANAGER = ApprovalNode.PURCHASE_MANAGER


def record_po_create(control: ControlPlane, **overrides):
    kwargs = {
        "object_ref": "PO-2026-0001",
        "risk_level": RiskLevel.LOW,
        "outcome": LedgerOutcome.SUCCESS,
        "idempotency_key": "K1",
    }
    kwargs.update(overrides)
    return control.record_action(LedgerActionType.PO_CREATE, **kwargs)


# ---------------------------------------------------------------------------
# 发布清单登记：阈值与审批矩阵共同登记为 supply_route_v1.0
# ---------------------------------------------------------------------------


def test_acc222_policy_release_registers_thresholds_and_matrix_together():
    assert DEFAULT_RELEASE_MANIFEST == {"supply_route_v1.0": POLICY_RELEASE}
    control = ControlPlane()
    assert control.policy_version == "supply_route_v1.0"

    release = DEFAULT_RELEASE_MANIFEST["supply_route_v1.0"]
    assert release.version == "supply_route_v1.0"
    assert release.thresholds_cny == (LOW_TIER_MAX_CNY, MIDDLE_TIER_MAX_CNY)
    assert release.thresholds_cny == (Decimal("10000"), Decimal("500000"))
    assert set(release.write_approvals) == {
        RiskLevel.LOW,
        RiskLevel.MEDIUM,
        RiskLevel.HIGH,
    }
    assert release.write_approvals[RiskLevel.LOW] == (
        PolicyOutcome.APPROVAL,
        (ApprovalNode.PURCHASE_MANAGER,),
    )
    assert release.write_approvals[RiskLevel.MEDIUM] == (
        PolicyOutcome.APPROVAL,
        (ApprovalNode.PURCHASE_MANAGER,),
    )
    assert release.write_approvals[RiskLevel.HIGH] == (
        PolicyOutcome.MULTI_APPROVAL,
        (
            ApprovalNode.PURCHASE_MANAGER,
            ApprovalNode.FINANCE_REVIEW,
            ApprovalNode.OWNER,
        ),
    )
    assert POLICY_RELEASE.version == "supply_route_v1.0"


# ---------------------------------------------------------------------------
# 受控模拟动作：补货计算、PO 创建、审批、ERP 写入
# ---------------------------------------------------------------------------


def test_acc222_ledger_records_fields_and_chronological_order():
    control = ControlPlane(clock=stepping_clock(), erp_registry=execution_registry())
    erp = SimulatedErp()

    intent = ActionIntent(ActionType.WRITE, Decimal("4800"), idempotency_key="K1")
    decision = decide_action_policy(intent, initiator=PLANNER, approvers=standard_pool())
    assert decision.outcome is PolicyOutcome.APPROVAL

    control.record_policy_decision(intent, decision, object_ref="SKU-001")
    control.record_action(
        LedgerActionType.REPLENISHMENT_CALC,
        object_ref="RUN-001",
        risk_level=decision.risk_level,
        outcome=LedgerOutcome.SUCCESS,
        idempotency_key="K1",
    )
    approval = control.create_approval(
        initiator=PLANNER,
        scope="STORE-A",
        required_nodes=(PURCHASE_MANAGER,),
        object_ref="PO-2026-0001",
        idempotency_key="K1",
        risk_level=decision.risk_level,
    )
    control.record_action(
        LedgerActionType.PO_CREATE,
        object_ref="PO-2026-0001",
        risk_level=decision.risk_level,
        outcome=LedgerOutcome.SUCCESS,
        approval_id=approval.approval_id,
        idempotency_key="K1",
    )
    control.submit(approval.approval_id, PLANNER)
    control.approve(approval.approval_id, PM_ALICE)
    control.execute(approval.approval_id, PLANNER, erp_writer=erp.write)

    records = control.records
    expected = [
        ("write", "SKU-001", "low", "approval", None),
        ("replenishment_calc", "RUN-001", "low", "success", None),
        ("po_create", "PO-2026-0001", "low", "success", approval.approval_id),
        ("approval_submit", "PO-2026-0001", "low", "submitted", approval.approval_id),
        ("approval_approve", "PO-2026-0001", "low", "approved", approval.approval_id),
        ("erp_write", "PO-2026-0001", "low", "executed", approval.approval_id),
    ]
    assert len(records) == len(expected)
    observed = [
        (
            record.action_type,
            record.object_ref,
            record.risk_level,
            record.outcome,
            record.approval_id,
        )
        for record in records
    ]
    assert observed == expected

    # 每条记录均含 FR-033 / §14.1.2 要求的字段与有效值。
    timestamps = []
    record_ids = []
    for record in records:
        assert isinstance(record.record_id, str) and record.record_id.strip()
        assert isinstance(record.action_type, str) and record.action_type.strip()
        assert isinstance(record.object_ref, str) and record.object_ref.strip()
        assert record.risk_level == RiskLevel.LOW
        assert isinstance(record.outcome, str) and record.outcome.strip()
        assert record.approval_id is None or isinstance(record.approval_id, str)
        assert record.idempotency_key == "K1"
        assert record.policy_version == "supply_route_v1.0"
        assert isinstance(record.created_at, datetime)
        assert record.created_at.tzinfo is not None
        record_ids.append(record.record_id)
        timestamps.append(record.created_at)

    assert len(set(record_ids)) == len(record_ids)
    assert timestamps == sorted(timestamps)
    assert len(set(timestamps)) == len(timestamps)
    assert len(erp.writes) == 1


# ---------------------------------------------------------------------------
# 未配置 policy_version 时拒绝写入且账本无记录
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("missing_version", [None, "", "   "])
def test_acc222_missing_policy_version_rejects_po_creation_without_ledger_record(
    missing_version,
):
    control = ControlPlane(policy_version=missing_version)

    with pytest.raises(PolicyVersionError) as exc_info:
        record_po_create(control)

    message = str(exc_info.value)
    assert "缺少策略版本" in message
    assert "PO" in message or "写入" in message
    assert control.records == ()


def test_missing_policy_version_also_blocks_decision_record_and_approval_creation():
    control = ControlPlane(policy_version=None)
    intent = ActionIntent(ActionType.WRITE, Decimal("4800"), idempotency_key="K1")
    decision = decide_action_policy(intent, initiator=PLANNER, approvers=standard_pool())

    with pytest.raises(PolicyVersionError):
        control.record_policy_decision(intent, decision, object_ref="SKU-001")
    with pytest.raises(PolicyVersionError):
        control.create_approval(
            initiator=PLANNER,
            required_nodes=(PURCHASE_MANAGER,),
            object_ref="PO-2026-0001",
            idempotency_key="K1",
            risk_level=RiskLevel.LOW,
        )

    assert control.records == ()
    with pytest.raises(ApprovalError):
        control.get_approval("A1")


# ---------------------------------------------------------------------------
# 发布清单未登记或未同时登记阈值与审批矩阵时禁止写入
# ---------------------------------------------------------------------------


def test_unregistered_policy_version_blocks_writes_without_ledger_record():
    control = ControlPlane(policy_version="supply_route_v9.9")

    with pytest.raises(PolicyVersionError) as exc_info:
        record_po_create(control)

    message = str(exc_info.value)
    assert "发布清单" in message or "登记" in message
    assert "supply_route_v9.9" in message
    assert control.records == ()

    with pytest.raises(PolicyVersionError):
        control.create_approval(
            initiator=PLANNER,
            required_nodes=(PURCHASE_MANAGER,),
            object_ref="PO-2026-0001",
            idempotency_key="K1",
            risk_level=RiskLevel.LOW,
        )
    assert control.records == ()


def test_empty_release_manifest_blocks_writes_without_ledger_record():
    control = ControlPlane(releases={})

    with pytest.raises(PolicyVersionError):
        record_po_create(control)

    assert control.records == ()


def _malformed_release(release: PolicyRelease) -> dict[str, PolicyRelease]:
    return {"supply_route_v1.0": release}


@pytest.mark.parametrize(
    "releases",
    [
        _malformed_release(
            PolicyRelease(
                version="supply_route_v1.0",
                thresholds_cny=(),
                read_outcome=POLICY_RELEASE.read_outcome,
                payment_outcome=POLICY_RELEASE.payment_outcome,
                write_approvals=POLICY_RELEASE.write_approvals,
            )
        ),
        _malformed_release(
            PolicyRelease(
                version="supply_route_v1.0",
                thresholds_cny=POLICY_RELEASE.thresholds_cny,
                read_outcome=POLICY_RELEASE.read_outcome,
                payment_outcome=POLICY_RELEASE.payment_outcome,
                write_approvals=MappingProxyType({}),
            )
        ),
        _malformed_release(
            PolicyRelease(
                version="supply_route_v2.0",
                thresholds_cny=POLICY_RELEASE.thresholds_cny,
                read_outcome=POLICY_RELEASE.read_outcome,
                payment_outcome=POLICY_RELEASE.payment_outcome,
                write_approvals=POLICY_RELEASE.write_approvals,
            )
        ),
        {"supply_route_v1.0": object()},
    ],
)
def test_incomplete_release_manifest_blocks_writes_without_ledger_record(releases):
    control = ControlPlane(releases=releases)

    with pytest.raises(PolicyVersionError) as exc_info:
        record_po_create(control)

    message = str(exc_info.value)
    assert "发布清单" in message
    assert control.records == ()


# ---------------------------------------------------------------------------
# 只追加、不可变、并发追加安全与重启提示
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", [
    {"thresholds_cny": (Decimal("1"), Decimal("2"))},
    {"payment_outcome": PolicyOutcome.AUTO},
    {"write_approvals": {
        **POLICY_RELEASE.write_approvals,
        RiskLevel.HIGH: (PolicyOutcome.APPROVAL, (PURCHASE_MANAGER,)),
    }},
])
def test_published_version_cannot_be_reused_for_different_rules(change):
    release = replace(POLICY_RELEASE, **change)
    control = ControlPlane(releases={release.version: release})
    with pytest.raises(PolicyVersionError):
        record_po_create(control)
    assert control.records == ()


def test_decision_cannot_be_reassigned_to_another_intent_key():
    intent = ActionIntent(ActionType.WRITE, Decimal("4800"), idempotency_key="K1")
    decision = decide_action_policy(intent, initiator=PLANNER, approvers=standard_pool())
    control = ControlPlane()
    with pytest.raises(ApprovalError, match="幂等键"):
        control.record_policy_decision(intent, decision, object_ref="SKU", idempotency_key="K2")
    assert control.records == ()
    control.record_policy_decision(intent, decision, object_ref="SKU", idempotency_key="K1")
    assert control.records_for("K1") == control.records


def test_acc222_rejects_mismatched_decision_version_before_append():
    control = ControlPlane()
    intent = ActionIntent(ActionType.WRITE, Decimal("4800"), idempotency_key="K1")
    decision = decide_action_policy(intent, initiator=PLANNER, approvers=standard_pool())
    stale = replace(decision, policy_version="supply_route_v0.9")
    with pytest.raises(PolicyVersionError, match="版本"):
        control.record_policy_decision(intent, stale, object_ref="SKU-001")
    assert control.records == ()


@pytest.mark.parametrize("outcome", ["success", "executed"])
def test_acc222_only_execute_can_record_successful_erp_write(outcome):
    control = ControlPlane()
    with pytest.raises(ApprovalError, match="ERP"):
        control.record_action("erp_write", object_ref="PO-1", outcome=outcome, idempotency_key="K1")
    assert control.records == ()


def test_ledger_is_append_only_and_records_are_immutable():
    control = ControlPlane(clock=stepping_clock())
    control.record_action(
        LedgerActionType.REPLENISHMENT_CALC,
        object_ref="RUN-001",
        outcome=LedgerOutcome.SUCCESS,
        idempotency_key="K1",
    )
    first = control.records[0]

    with pytest.raises(FrozenInstanceError):
        first.outcome = "tampered"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        control.records.append(first)  # type: ignore[attr-defined]

    record_po_create(control)
    records = control.records
    assert len(records) == 2
    assert records[0] == first
    assert records[0].outcome == "success"
    assert records[1].record_id != records[0].record_id
    assert isinstance(records, tuple)


def test_ledger_restart_notice_declares_in_memory_scope():
    control = ControlPlane()
    assert control.restart_notice == LEDGER_RESTART_NOTICE
    assert "重启" in control.restart_notice
    assert "丢失" in control.restart_notice
    assert "内存" in control.restart_notice or "进程" in control.restart_notice


def test_concurrent_appends_produce_unique_ordered_records():
    control = ControlPlane(clock=stepping_clock())
    count = 10
    barrier = Barrier(count)

    def append(index: int):
        barrier.wait()
        return control.record_action(
            LedgerActionType.REPLENISHMENT_CALC,
            object_ref=f"SKU-{index:03d}",
            outcome=LedgerOutcome.SUCCESS,
            idempotency_key=f"K{index}",
        )

    with ThreadPoolExecutor(max_workers=count) as pool:
        recorded = list(pool.map(append, range(count)))

    records = control.records
    assert len(records) == count
    assert len({record.record_id for record in records}) == count
    assert [record.record_id for record in records] == [
        record.record_id for record in recorded
    ] or {record.record_id for record in recorded} == {
        record.record_id for record in records
    }
    timestamps = [record.created_at for record in records]
    assert timestamps == sorted(timestamps)
    for index in range(count):
        assert [r.object_ref for r in control.records_for(f"K{index}")] == [
            f"SKU-{index:03d}"
        ]


def test_record_action_rejects_invalid_reference_and_inputs_without_appending():
    control = ControlPlane()
    approval = control.create_approval(
        initiator=PLANNER,
        required_nodes=(PURCHASE_MANAGER,),
        object_ref="PO-1",
        idempotency_key="K1",
        risk_level=RiskLevel.LOW,
    )
    assert isinstance(control.get_approval(approval.approval_id), object)

    with pytest.raises(ApprovalError):
        record_po_create(control, approval_id="A-UNKNOWN")
    with pytest.raises(ApprovalError):
        record_po_create(control, object_ref="")
    with pytest.raises(ApprovalError):
        record_po_create(control, outcome="")
    with pytest.raises(ApprovalError):
        record_po_create(control, risk_level="extreme")
    with pytest.raises(ApprovalError):
        record_po_create(control, idempotency_key="")
    with pytest.raises(ApprovalError):
        control.record_action("", object_ref="PO-1", outcome="success")

    assert control.records == ()
