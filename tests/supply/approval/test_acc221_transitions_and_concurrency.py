"""ACC-221：审批正常流转、驳回终态与并发批准仅一次生效。

依据：specs/assets/FR-032.yaml、S-001 §8.2.14、§9.2.5、§17 ACC-221、
Q-014（多审串行、节点人员互异、任一驳回即停）、ADR-0001（单进程写锁与原子发布）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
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

from approval_support import execution_registry
from approval_support import stepping_clock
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


def create_approval(control: ControlPlane, *, nodes=(PURCHASE_MANAGER,), initiator=PLANNER, scope="STORE-A"):
    return control.create_approval(
        initiator=initiator,
        scope=scope,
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


@pytest.mark.parametrize("risk,nodes", [
    (RiskLevel.HIGH, (PURCHASE_MANAGER,)),
    (RiskLevel.HIGH, (FINANCE_REVIEW, PURCHASE_MANAGER, OWNER)),
    (RiskLevel.MEDIUM, (OWNER,)),
    (None, (PURCHASE_MANAGER,)),
])
def test_scoped_approval_requires_published_chain(risk, nodes):
    control = ControlPlane()
    with pytest.raises(ApprovalError):
        control.create_approval(
            initiator=PLANNER, scope="STORE-A", required_nodes=nodes,
            object_ref="PO1", risk_level=risk, idempotency_key="K1",
        )
    assert control.records == ()


def test_scoped_approval_requires_key():
    with pytest.raises(ApprovalError, match="幂等键"):
        ControlPlane().create_approval(
            initiator=PLANNER, scope="STORE-A", required_nodes=(PURCHASE_MANAGER,),
            object_ref="PO1", risk_level=RiskLevel.LOW,
        )


def _ready(control):
    ref = create_approval(control).approval_id
    control.submit(ref, PLANNER)
    control.approve(ref, PM_ALICE)
    return ref


def test_old_session_reference_cannot_execute_new_form():
    old = _ready(ControlPlane())
    current = ControlPlane(erp_registry=execution_registry())
    new = _ready(current)
    erp = SimulatedErp()
    with pytest.raises(ApprovalError):
        current.execute(old, PLANNER, erp_writer=erp.write)
    assert new != old
    assert current.get_approval(new).state is ApprovalState.APPROVED
    assert erp.writes == []


def test_two_approvals_for_same_key_only_write_once():
    control = ControlPlane(erp_registry=execution_registry())
    first, second = _ready(control), _ready(control)
    erp = SimulatedErp()
    results, errors = run_concurrently([
        lambda ref=ref: control.execute(ref, PLANNER, erp_writer=erp.write)
        for ref in (first, second)
    ])
    assert len(erp.writes) == 1
    assert sum(isinstance(error, ApprovalStateError) for error in errors) == 1
    assert sum(item is not None for item in results) == 1
    assert [r.action_type for r in control.records_for("K1")].count("erp_write") == 1


def test_clock_reentry_cannot_execute_approved_form_twice():
    now = stepping_clock()
    erp = SimulatedErp()
    reenter = False

    def clock():
        nonlocal reenter
        if reenter:
            reenter = False
            try:
                control.execute(ref, PLANNER, erp_writer=erp.write)
            except ApprovalStateError:
                pass
        return now()

    control = ControlPlane(clock=clock, erp_registry=execution_registry())
    ref = _ready(control)
    reenter = True
    control.execute(ref, PLANNER, erp_writer=erp.write)
    assert len(erp.writes) == 1
    assert [r.action_type for r in control.records].count("erp_write") == 1
    assert control.get_approval(ref).state is ApprovalState.EXECUTED


@pytest.mark.parametrize("naive", [True, False])
def test_unusable_time_rejected_before_erp_and_retry_is_safe(naive):
    now = stepping_clock()
    first, second, third = now(), now(), now()
    times = iter([first, second, third.replace(tzinfo=None) if naive else first, third])
    control = ControlPlane(clock=lambda: next(times), erp_registry=execution_registry())
    ref = _ready(control)
    erp = SimulatedErp()
    before = control.records
    with pytest.raises(ApprovalError, match="时间"):
        control.execute(ref, PLANNER, erp_writer=erp.write)
    assert control.records == before and not erp.writes
    assert control.get_approval(ref).state is ApprovalState.APPROVED
    control.execute(ref, PLANNER, erp_writer=erp.write)
    assert len(erp.writes) == 1 and control.records[-1].created_at == third


def test_concurrent_execution_prepares_timestamp_before_writing():
    now = stepping_clock()
    timestamps = iter([now(), now(), None, now()])
    control = ControlPlane(clock=lambda: next(timestamps), erp_registry=execution_registry())
    ref = _ready(control)
    erp = SimulatedErp()
    results, errors = run_concurrently([lambda: control.execute(ref, PLANNER, erp_writer=erp.write)] * 2)
    assert sum(isinstance(error, ApprovalError) for error in errors) == 1
    assert sum(item is not None for item in results) == 1
    assert len(erp.writes) == 1
    assert [row.action_type for row in control.records].count("erp_write") == 1
    assert control.get_approval(ref).state is ApprovalState.EXECUTED


@pytest.mark.parametrize("operation", ["execute", "reject"])
def test_callback_cannot_change_executing_approval(operation):
    control = ControlPlane(erp_registry=execution_registry())
    ref = _ready(control)
    erp = SimulatedErp()

    def write(form):
        with pytest.raises(ApprovalStateError):
            if operation == "execute":
                control.execute(ref, PLANNER, erp_writer=erp.write)
            else:
                control.reject(ref, PM_ALICE)
        return erp.write(form)

    assert control.execute(ref, PLANNER, erp_writer=write).state is ApprovalState.EXECUTED
    assert len(erp.writes) == 1
    assert [r.action_type for r in control.records] == ["approval_submit", "approval_approve", "erp_write"]


@pytest.mark.parametrize("obj,key", [("PO2", "K1"), ("PO-2026-0001", "K2")])
def test_po_link_must_match_form_and_key(obj, key):
    control = ControlPlane()
    ref = create_approval(control).approval_id
    with pytest.raises(ApprovalError):
        control.record_action("po_create", object_ref=obj, idempotency_key=key,
                              approval_id=ref, outcome="success")
    assert control.records == ()


def test_acc221_submit_approve_execute_reaches_executed_state():
    control = ControlPlane(erp_registry=execution_registry())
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
    control = ControlPlane(erp_registry=execution_registry())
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
    control = ControlPlane(erp_registry=execution_registry())
    first = create_approval(control)
    control.submit(first.approval_id, PLANNER)
    control.reject(first.approval_id, PM_ALICE)
    assert control.get_approval(first.approval_id).state is ApprovalState.REJECTED

    second = create_approval(control, scope=None)
    assert second.approval_id != first.approval_id
    assert second.state is ApprovalState.DRAFT
    control.submit(second.approval_id, PLANNER)
    control.approve(second.approval_id, PM_ALICE)
    control.execute(second.approval_id, PLANNER)

    assert control.get_approval(first.approval_id).state is ApprovalState.REJECTED
    assert control.get_approval(second.approval_id).state is ApprovalState.EXECUTED
    records = control.records_for_approval(second.approval_id)
    assert [record.action_type for record in records] == [
        "approval_submit", "approval_approve", "approval_execute"
    ]
    assert records[-1].outcome == "executed"


def test_erp_writer_failure_leaves_state_approved_and_no_erp_ledger_record():
    control = ControlPlane(erp_registry=execution_registry())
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
    control = ControlPlane(erp_registry=execution_registry())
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


@pytest.mark.parametrize("stage", ["DRAFT", "PENDING", "APPROVED"])
def test_q073_rejection_checks_initiator_and_scope(stage):
    control = ControlPlane()
    approval = create_approval(control, initiator=PM_INITIATOR)
    key = approval.approval_id
    if stage != "DRAFT":
        control.submit(key, PM_INITIATOR)
    if stage == "APPROVED":
        control.approve(key, PM_ALICE)
    before = control.records
    with pytest.raises(PermissionDenied):
        control.reject(key, PM_INITIATOR)
    outsider = replace(PM_BOB, stores={"STORE-B"})
    with pytest.raises(PermissionDenied):
        control.reject(key, outsider)
    if stage == "PENDING":
        with pytest.raises(PermissionDenied):
            control.approve(key, outsider)
    assert control.records == before
    assert control.get_approval(key).state.value == stage
    assert control.reject(key, PM_BOB).state is ApprovalState.REJECTED


def test_pending_reject_requires_current_node_authorization_and_rejects_initiator():
    control = ControlPlane(erp_registry=execution_registry())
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
    control = ControlPlane(erp_registry=execution_registry())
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
    control = ControlPlane(erp_registry=execution_registry())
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
    control = ControlPlane(erp_registry=execution_registry())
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
    control = ControlPlane(erp_registry=execution_registry())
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
        control = ControlPlane(erp_registry=execution_registry())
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
        control = ControlPlane(erp_registry=execution_registry())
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
        control = ControlPlane(erp_registry=execution_registry())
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
