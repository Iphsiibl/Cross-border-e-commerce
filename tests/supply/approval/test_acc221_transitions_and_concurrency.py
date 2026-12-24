"""ACC-221：审批正常流转、驳回终态与并发批准仅一次生效。

依据：specs/assets/FR-032.yaml、S-001 §8.2.14、§9.2.5、§17 ACC-221、
Q-014（多审串行、节点人员互异、任一驳回即停）、ADR-0001（单进程写锁与原子发布）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from access.scope import PermissionDenied
from supply.approval import (
    ApprovalError,
    ApprovalState,
    ApprovalStateError,
    ControlPlane,
    LedgerActionType,
)
from supply.policy import ApprovalNode, RiskLevel

from approval_support import (
    FIN_CAROL,
    FIN_INITIATOR,
    OWNER_DAVE,
    PLANNER,
    PM_ALICE,
    PM_BOB,
    PM_INITIATOR,
    SimulatedErp,
    make_identity,
)

PURCHASE_MANAGER = ApprovalNode.PURCHASE_MANAGER
FINANCE_REVIEW = ApprovalNode.FINANCE_REVIEW
OWNER = ApprovalNode.OWNER


def create_approval(control: ControlPlane, *, nodes=(PURCHASE_MANAGER,), initiator=PLANNER):
    return control.create_approval(
        initiator=initiator,
        required_nodes=tuple(nodes),
        object_ref="PO-2026-0001",
        idempotency_key="K1",
        risk_level=RiskLevel.LOW if len(nodes) <= 1 else RiskLevel.HIGH,
    )


def run_concurrently(actions):
    """用线程屏障同时发起操作，返回 (结果列表, 异常列表)。"""
    barrier = Barrier(len(actions))
    results: list[object] = [None] * len(actions)
    errors: list[BaseException | None] = [None] * len(actions)

    def worker(index: int) -> None:
        barrier.wait()
        try:
            results[index] = actions[index]()
        except BaseException as exc:  # noqa: BLE001 - 测试记录所有异常供断言
            errors[index] = exc

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        list(pool.map(worker, range(len(actions))))
    return results, errors


# ---------------------------------------------------------------------------
# 正常流转与驳回终态
# ---------------------------------------------------------------------------


def test_acc221_submit_approve_execute_reaches_executed_state():
    control = ControlPlane()
    erp = SimulatedErp()
    approval = create_approval(control)
    approval_id = approval.approval_id

    assert approval.state is ApprovalState.DRAFT
    assert control.submit(approval_id, PLANNER).state is ApprovalState.PENDING
    assert control.approve(approval_id, PM_ALICE).state is ApprovalState.APPROVED
    assert control.execute(approval_id, PLANNER, erp_writer=erp.write).state is ApprovalState.EXECUTED

    final = control.get_approval(approval_id)
    assert final.state is ApprovalState.EXECUTED
    assert [step.approver_id for step in final.approved_steps] == [PM_ALICE.identity_id]
    assert len(erp.writes) == 1
    # 模拟 ERP 写入只接收已批准快照，写入成功后审批单才转为 EXECUTED。
    assert erp.writes[0].approval_id == approval_id
    assert erp.writes[0].state is ApprovalState.APPROVED

    records = control.records
    assert [record.action_type for record in records] == [
        LedgerActionType.APPROVAL_SUBMIT.value,
        LedgerActionType.APPROVAL_APPROVE.value,
        LedgerActionType.ERP_WRITE.value,
    ]
    assert [record.outcome for record in records] == ["submitted", "approved", "executed"]
    assert all(record.approval_id == approval_id for record in records)


def test_acc221_reject_from_pending_is_terminal_and_blocks_approval():
    control = ControlPlane()
    erp = SimulatedErp()
    approval = create_approval(control)
    approval_id = approval.approval_id
    control.submit(approval_id, PLANNER)
    control.reject(approval_id, PM_ALICE)

    rejected = control.get_approval(approval_id)
    assert rejected.state is ApprovalState.REJECTED

    with pytest.raises(ApprovalStateError) as exc_info:
        control.approve(approval_id, PM_BOB)
    message = str(exc_info.value)
    assert "驳回" in message and ("新建" in message or "REJECTED" in message)

    assert control.get_approval(approval_id).state is ApprovalState.REJECTED
    assert erp.writes == []

    # 终态不可再提交、批准、驳回或执行。
    for operation in (
        lambda: control.submit(approval_id, PLANNER),
        lambda: control.approve(approval_id, PM_BOB),
        lambda: control.reject(approval_id, PM_BOB),
        lambda: control.execute(approval_id, PLANNER, erp_writer=erp.write),
    ):
        with pytest.raises(ApprovalStateError):
            operation()

    assert control.get_approval(approval_id).state is ApprovalState.REJECTED
    assert erp.writes == []
    assert [record.action_type for record in control.records] == [
        "approval_submit",
        "approval_reject",
    ]
    assert control.records[-1].outcome == "rejected"


def test_rejected_form_requires_new_approval_form():
    control = ControlPlane()
    first = create_approval(control)
    control.submit(first.approval_id, PLANNER)
    control.reject(first.approval_id, PM_ALICE)
    assert control.get_approval(first.approval_id).state is ApprovalState.REJECTED

    second = create_approval(control)
    assert second.approval_id != first.approval_id
    assert second.state is ApprovalState.DRAFT
    control.submit(second.approval_id, PLANNER)
    control.approve(second.approval_id, PM_ALICE)
    control.execute(second.approval_id, PLANNER)

    assert control.get_approval(first.approval_id).state is ApprovalState.REJECTED
    assert control.get_approval(second.approval_id).state is ApprovalState.EXECUTED


def test_erp_writer_failure_leaves_state_approved_and_no_erp_ledger_record():
    control = ControlPlane()
    approval = create_approval(control)
    approval_id = approval.approval_id
    control.submit(approval_id, PLANNER)
    control.approve(approval_id, PM_ALICE)
    before = control.records

    def failing_writer(_approval):
        raise RuntimeError("simulated erp failure")

    with pytest.raises(RuntimeError):
        control.execute(approval_id, PLANNER, erp_writer=failing_writer)

    assert control.get_approval(approval_id).state is ApprovalState.APPROVED
    assert control.records == before

    erp = SimulatedErp()
    control.execute(approval_id, PLANNER, erp_writer=erp.write)
    assert control.get_approval(approval_id).state is ApprovalState.EXECUTED
    assert len(erp.writes) == 1
    assert [record.action_type for record in control.records] == [
        "approval_submit",
        "approval_approve",
        "erp_write",
    ]


def test_reject_is_allowed_from_draft_and_from_approved_before_execution():
    control = ControlPlane()
    draft = create_approval(control)
    control.reject(draft.approval_id, PM_ALICE)
    assert control.get_approval(draft.approval_id).state is ApprovalState.REJECTED

    approved = create_approval(control)
    control.submit(approved.approval_id, PLANNER)
    control.approve(approved.approval_id, PM_ALICE)
    assert control.get_approval(approved.approval_id).state is ApprovalState.APPROVED
    control.reject(approved.approval_id, PM_ALICE)
    assert control.get_approval(approved.approval_id).state is ApprovalState.REJECTED

    with pytest.raises(ApprovalStateError):
        control.execute(approved.approval_id, PLANNER)


def test_pending_reject_requires_current_node_authorization_and_rejects_initiator():
    control = ControlPlane()
    approval = create_approval(control)
    control.submit(approval.approval_id, PLANNER)

    with pytest.raises(PermissionDenied):
        control.reject(approval.approval_id, FIN_CAROL)
    with pytest.raises(PermissionDenied) as exc_info:
        control.reject(approval.approval_id, PLANNER)
    assert "发起人" in str(exc_info.value)
    assert control.get_approval(approval.approval_id).state is ApprovalState.PENDING


# ---------------------------------------------------------------------------
# 多审串行、节点互异、任一驳回即停
# ---------------------------------------------------------------------------


def test_acc221_multi_approval_is_serial_in_chain_order():
    control = ControlPlane()
    erp = SimulatedErp()
    approval = create_approval(
        control,
        nodes=(PURCHASE_MANAGER, FINANCE_REVIEW, OWNER),
    )
    approval_id = approval.approval_id
    control.submit(approval_id, PLANNER)

    first = control.approve(approval_id, PM_ALICE)
    assert first.state is ApprovalState.PENDING
    assert first.current_node == FINANCE_REVIEW
    assert first.approved_steps[-1].approver_id == PM_ALICE.identity_id

    # 未轮到负责人节点时不能越序批准。
    with pytest.raises(PermissionDenied):
        control.approve(approval_id, OWNER_DAVE)
    assert control.get_approval(approval_id).state is ApprovalState.PENDING
    assert control.get_approval(approval_id).current_node == FINANCE_REVIEW

    second = control.approve(approval_id, FIN_CAROL)
    assert second.state is ApprovalState.PENDING
    assert second.current_node == OWNER

    third = control.approve(approval_id, OWNER_DAVE)
    assert third.state is ApprovalState.APPROVED
    assert third.current_node is None

    executed = control.execute(approval_id, PLANNER, erp_writer=erp.write)
    assert executed.state is ApprovalState.EXECUTED
    assert len(erp.writes) == 1

    approve_records = [
        record for record in control.records if record.action_type == "approval_approve"
    ]
    assert len(approve_records) == 3
    assert all(record.outcome == "approved" for record in approve_records)


def test_acc221_multi_approval_rejection_at_any_node_stops_the_chain():
    control = ControlPlane()
    erp = SimulatedErp()
    approval = create_approval(
        control,
        nodes=(PURCHASE_MANAGER, FINANCE_REVIEW, OWNER),
    )
    approval_id = approval.approval_id
    control.submit(approval_id, PLANNER)
    control.approve(approval_id, PM_ALICE)

    control.reject(approval_id, FIN_CAROL)

    rejected = control.get_approval(approval_id)
    assert rejected.state is ApprovalState.REJECTED
    assert [step.node for step in rejected.approved_steps] == [PURCHASE_MANAGER]
    with pytest.raises(ApprovalStateError):
        control.approve(approval_id, OWNER_DAVE)
    with pytest.raises(ApprovalStateError):
        control.execute(approval_id, PLANNER, erp_writer=erp.write)
    assert erp.writes == []
    assert [record.action_type for record in control.records] == [
        "approval_submit",
        "approval_approve",
        "approval_reject",
    ]


def test_acc221_same_person_cannot_approve_two_distinct_nodes():
    control = ControlPlane()
    dual = make_identity(
        "dual-grant",
        nodes=(PURCHASE_MANAGER, FINANCE_REVIEW),
    )
    approval = create_approval(
        control,
        nodes=(PURCHASE_MANAGER, FINANCE_REVIEW, OWNER),
    )
    approval_id = approval.approval_id
    control.submit(approval_id, PLANNER)
    control.approve(approval_id, dual)

    with pytest.raises(PermissionDenied) as exc_info:
        control.approve(approval_id, dual)
    assert "互异" in str(exc_info.value) or "人员" in str(exc_info.value)
    assert control.get_approval(approval_id).state is ApprovalState.PENDING
    assert control.get_approval(approval_id).current_node == FINANCE_REVIEW

    # 换一名财务后链可继续。
    control.approve(approval_id, FIN_CAROL)
    control.approve(approval_id, OWNER_DAVE)
    assert control.get_approval(approval_id).state is ApprovalState.APPROVED


def test_initiator_cannot_self_approve_a_later_node_in_multi_approval():
    control = ControlPlane()
    approval = create_approval(
        control,
        nodes=(PURCHASE_MANAGER, FINANCE_REVIEW, OWNER),
        initiator=FIN_INITIATOR,
    )
    approval_id = approval.approval_id
    control.submit(approval_id, FIN_INITIATOR)
    control.approve(approval_id, PM_ALICE)

    with pytest.raises(PermissionDenied) as exc_info:
        control.approve(approval_id, FIN_INITIATOR)
    assert "自审" in str(exc_info.value)
    assert control.get_approval(approval_id).state is ApprovalState.PENDING

    control.approve(approval_id, FIN_CAROL)
    control.approve(approval_id, OWNER_DAVE)
    assert control.get_approval(approval_id).state is ApprovalState.APPROVED


# ---------------------------------------------------------------------------
# 并发批准仅一次生效、账本仅一条批准记录；并发执行仅一次 ERP 写入
# ---------------------------------------------------------------------------


def test_acc221_concurrent_approvals_only_one_takes_effect_and_one_ledger_record():
    for _ in range(10):
        control = ControlPlane()
        approval = create_approval(control)
        approval_id = approval.approval_id
        control.submit(approval_id, PLANNER)

        results, errors = run_concurrently(
            [
                lambda: control.approve(approval_id, PM_ALICE),
                lambda: control.approve(approval_id, PM_BOB),
            ]
        )

        successes = [result for result in results if result is not None]
        failures = [error for error in errors if error is not None]
        assert len(successes) == 1
        assert len(failures) == 1
        assert isinstance(failures[0], ApprovalError)
        assert str(failures[0]).strip()

        final = control.get_approval(approval_id)
        assert final.state is ApprovalState.APPROVED
        assert len(final.approved_steps) == 1
        assert final.approved_steps[0].approver_id in (
            PM_ALICE.identity_id,
            PM_BOB.identity_id,
        )

        approve_records = [
            record for record in control.records if record.action_type == "approval_approve"
        ]
        assert len(approve_records) == 1
        assert approve_records[0].approval_id == approval_id
        assert approve_records[0].outcome == "approved"
        assert len(control.records) == 2  # submit + 一次批准


def test_concurrent_execute_only_once_and_single_erp_write():
    for _ in range(5):
        control = ControlPlane()
        erp = SimulatedErp()
        approval = create_approval(control)
        approval_id = approval.approval_id
        control.submit(approval_id, PLANNER)
        control.approve(approval_id, PM_ALICE)

        results, errors = run_concurrently(
            [
                lambda: control.execute(approval_id, PLANNER, erp_writer=erp.write),
                lambda: control.execute(approval_id, PLANNER, erp_writer=erp.write),
            ]
        )

        assert len([result for result in results if result is not None]) == 1
        failures = [error for error in errors if error is not None]
        assert len(failures) == 1
        assert isinstance(failures[0], ApprovalError)
        assert control.get_approval(approval_id).state is ApprovalState.EXECUTED
        assert len(erp.writes) == 1
        erp_records = [
            record for record in control.records if record.action_type == "erp_write"
        ]
        assert len(erp_records) == 1


def test_concurrent_approve_and_submit_still_serialize_cleanly():
    """并发提交与批准时，批准若先看到 DRAFT 必须被拒且不写账本，状态保持一致。"""
    for _ in range(5):
        control = ControlPlane()
        approval = create_approval(control)
        approval_id = approval.approval_id

        results, errors = run_concurrently(
            [
                lambda: control.submit(approval_id, PLANNER),
                lambda: control.approve(approval_id, PM_ALICE),
            ]
        )
        submitted = [r for r in results if r is not None]
        failures = [e for e in errors if e is not None]
        state = control.get_approval(approval_id).state
        if state is ApprovalState.APPROVED:
            # 提交先执行、批准后执行：两次成功，状态为 APPROVED。
            assert len(submitted) == 2
            assert failures == []
            assert [record.action_type for record in control.records] == [
                "approval_submit",
                "approval_approve",
            ]
        else:
            # 批准先看到 DRAFT 被拒，提交随后成功：状态 PENDING。
            assert state is ApprovalState.PENDING
            assert len(submitted) == 1
            assert len(failures) == 1
            assert isinstance(failures[0], ApprovalError)
            assert [record.action_type for record in control.records] == [
                "approval_submit"
            ]
