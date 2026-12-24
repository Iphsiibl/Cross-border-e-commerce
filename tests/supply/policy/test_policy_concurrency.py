"""并发与副作用：策略判定为只读判定（FR-030、FR-031【并发与副作用】）。"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation, localcontext

from supply.policy import (
    ActionIntent,
    ActionType,
    PolicyOutcome,
    decide_action_policy,
)

from policy_support import planner_initiator, standard_pool


def test_concurrent_decisions_are_consistent_and_readonly():
    approvers = standard_pool()
    initiator = planner_initiator()
    cases = [
        (
            ActionIntent(ActionType.WRITE, Decimal("9999.99")),
            initiator,
            approvers,
            PolicyOutcome.APPROVAL,
            ("pm-alice",),
        ),
        (
            ActionIntent(ActionType.WRITE, Decimal("500000.01")),
            initiator,
            approvers,
            PolicyOutcome.MULTI_APPROVAL,
            ("pm-alice", "fin-carol", "owner-dave"),
        ),
        (
            ActionIntent(ActionType.PAYMENT, Decimal("100")),
            None,
            (),
            PolicyOutcome.DENY,
            (),
        ),
        (
            ActionIntent(ActionType.READ, Decimal("1000000")),
            None,
            (),
            PolicyOutcome.AUTO,
            (),
        ),
        (
            ActionIntent(ActionType.WRITE, None),
            initiator,
            approvers,
            None,
            (),
        ),
        (
            ActionIntent("foo", Decimal("100")),
            initiator,
            approvers,
            PolicyOutcome.DENY,
            (),
        ),
    ]
    jobs = cases * 4
    barrier = threading.Barrier(len(jobs))

    def worker(job):
        intent, init, pool, expected_outcome, expected_ids = job
        barrier.wait()
        observed = []
        for _ in range(10):
            decision = decide_action_policy(intent, initiator=init, approvers=pool)
            observed.append((decision.outcome, decision.approver_ids))
        return observed == [(expected_outcome, expected_ids)] * 10

    with ThreadPoolExecutor(max_workers=len(jobs)) as executor:
        outcomes = list(executor.map(worker, jobs))

    assert outcomes == [True] * len(jobs)
    assert len(approvers) == 4


def test_decision_does_not_mutate_decimal_amount_or_pool():
    approvers = standard_pool()
    snapshot = list(approvers)
    amount = Decimal("500000.005")

    decision = decide_action_policy(
        ActionIntent(ActionType.WRITE, amount),
        initiator=planner_initiator(),
        approvers=approvers,
    )

    assert decision.outcome is PolicyOutcome.MULTI_APPROVAL
    assert amount == Decimal("500000.005")
    assert approvers == snapshot


def test_invalid_amount_has_same_stop_reason_in_concurrent_decimal_contexts():
    barrier = threading.Barrier(2)

    def decide(trap):
        with localcontext() as context:
            context.traps[InvalidOperation] = trap
            barrier.wait(timeout=5)
            decision = decide_action_policy(ActionIntent(ActionType.WRITE, "not-a-number"))
            assert context.traps[InvalidOperation] is trap
            return decision

    with ThreadPoolExecutor(max_workers=2) as executor:
        trapping, quiet = executor.map(decide, (True, False))

    assert trapping == quiet
    assert trapping.stopped
    assert trapping.risk_level is None
    assert "无法解析" in trapping.stop_reason
