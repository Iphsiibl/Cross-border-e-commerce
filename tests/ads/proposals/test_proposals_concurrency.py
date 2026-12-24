"""T-402 并发、只读与零写入验证。

覆盖并发审批仅一次生效、并发创建唯一编号、并发动作请求均不写入
模拟广告账户，以及只读评估在不同线程结果一致。先于实现编写，首轮预期失败。
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from ads.proposals import (
    L2_APPROVAL_NODE,
    L2_REQUIRED_REASON,
    AdActionType,
    AdProposalService,
    AggregateRequest,
    SampleInfo,
    SearchTermClaimRequest,
    SimulatedAdAccount,
    evaluate_aggregate_request,
    evaluate_search_term_claim,
)
from proposal_support import ads_lead, ads_operator, make_fact, make_identity, make_proposal_request, reader


def test_concurrent_read_only_evaluations_are_deterministic():
    actor = reader()
    aggregate_request = AggregateRequest(
        records=[make_fact(spend_cents=10000, sales_cents=80000)], metric="acos"
    )
    claim_request = SearchTermClaimRequest(
        search_term="blue widget",
        claim="断言无效",
        sample=SampleInfo(clicks=29, attributed_orders=20, attribution_mature=True),
    )

    def run(_: int):
        decision = evaluate_aggregate_request(aggregate_request, actor=actor)
        claim = evaluate_search_term_claim(claim_request, actor=actor)
        return (
            decision.blocked,
            decision.value,
            decision.display,
            claim.rejected,
            claim.reason,
            claim.alternative,
        )

    reference = run(0)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(32)))
    assert outcomes == [reference] * 32
    assert reference[0] is False
    assert reference[3] is True


def test_concurrent_approvals_only_one_transition_and_zero_writes():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    initiator = make_identity("initiator", nodes=(L2_APPROVAL_NODE,))
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET), initiator=initiator
    )
    leads = [ads_lead(f"lead-{i}") for i in range(6)]
    approvers = [initiator, *leads]
    barrier = Barrier(len(approvers))

    def approve(approver):
        barrier.wait()
        return approver.identity_id, service.approve_proposal(proposal.proposal_id, approver=approver)

    with ThreadPoolExecutor(max_workers=len(approvers)) as pool:
        results = list(pool.map(approve, approvers))

    approved = [item for item in results if item[1].approved]
    assert len(approved) == 1
    approved_by = approved[0][0]
    assert approved_by in {lead.identity_id for lead in leads}
    assert all(not item[1].approved for item in results if item[0] != approved_by)

    final = service.get_proposal(proposal.proposal_id, reader=initiator)
    assert final.status == "已批准待外部执行"
    assert final.approver_id == approved_by
    assert [e.event for e in service.audit_entries].count("approval_granted") == 1
    assert account.write_count == 0


def test_concurrent_unapproved_action_requests_all_rejected_zero_writes():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    operator = ads_operator()
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BID), initiator=operator
    )
    barrier = Barrier(8)

    def request_action(_: int):
        barrier.wait()
        return service.request_action(proposal.proposal_id, actor=operator)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(request_action, range(8)))
    assert all(result.rejected for result in results)
    assert all(not result.delivered for result in results)
    assert all(L2_REQUIRED_REASON in result.reason for result in results)
    assert service.get_proposal(proposal.proposal_id, reader=operator).status == "待审批"
    assert account.write_count == 0


def test_concurrent_action_requests_after_approval_all_deliver_only_proposal():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    operator = ads_operator()
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.NEGATIVE_KEYWORD), initiator=operator
    )
    assert service.approve_proposal(proposal.proposal_id, approver=ads_lead()).approved
    barrier = Barrier(8)

    def request_action(_: int):
        barrier.wait()
        return service.request_action(proposal.proposal_id, actor=operator)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(request_action, range(8)))
    assert all(result.delivered for result in results)
    assert all(not result.rejected for result in results)
    assert all(result.proposal.status == "已批准待外部执行" for result in results)
    assert service.get_proposal(proposal.proposal_id, reader=operator).status == "已批准待外部执行"
    assert account.write_count == 0


def test_concurrent_proposal_creation_gets_unique_ids_and_zero_writes():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    operator = ads_operator()
    barrier = Barrier(8)

    def create(index: int):
        barrier.wait()
        return service.create_proposal(
            make_proposal_request(AdActionType.BUDGET, question=f"活动 {index} 花费上升"),
            initiator=operator,
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        proposals = list(pool.map(create, range(8)))
    ids = [proposal.proposal_id for proposal in proposals]
    assert len(set(ids)) == 8
    assert len(ids) == 8
    assert all(proposal.status == "待审批" for proposal in proposals)
    assert [e.event for e in service.audit_entries].count("proposal_created") == 8
    assert account.write_count == 0
