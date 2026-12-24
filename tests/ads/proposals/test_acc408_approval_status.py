"""T-402 / FR-072 审批状态与边界（ACC-408）。

发起人提交改预算建议后由发起人自己审批被拒绝；由非发起人的获授权广告
负责人审批后，建议单状态为「已批准待外部执行」，模拟广告账户写入次数为 0。
先于实现编写，首轮预期失败。
"""

from ads.proposals import (
    L2_APPROVAL_NODE,
    PROPOSAL_STATUS_APPROVED,
    PROPOSAL_STATUS_PENDING,
    AdActionType,
    AdProposalService,
    SimulatedAdAccount,
)
from proposal_support import ads_lead, ads_operator, make_identity, make_proposal_request


def test_acc408_self_approval_rejected_then_nonself_lead_approved_pending_external():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    initiator = make_identity("ads-operator-self", nodes=(L2_APPROVAL_NODE,))
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET), initiator=initiator
    )
    assert proposal.status == PROPOSAL_STATUS_PENDING

    self_result = service.approve_proposal(proposal.proposal_id, approver=initiator)
    assert self_result.approved is False
    assert self_result.reason is not None
    assert self_result.proposal is not None
    assert self_result.proposal.status == PROPOSAL_STATUS_PENDING
    assert account.write_count == 0

    lead = ads_lead()
    approved = service.approve_proposal(proposal.proposal_id, approver=lead)
    assert approved.approved is True
    assert approved.reason is None
    assert approved.proposal is not None
    assert approved.proposal.status == PROPOSAL_STATUS_APPROVED == "已批准待外部执行"
    assert approved.proposal.approver_id == lead.identity_id
    assert service.get_proposal(proposal.proposal_id, reader=lead).status == "已批准待外部执行"
    assert account.write_count == 0


def test_only_authorized_nonself_lead_and_status_transition_once():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET), initiator=ads_operator()
    )
    first = service.approve_proposal(proposal.proposal_id, approver=ads_lead("lead-1"))
    assert first.approved is True
    second = service.approve_proposal(proposal.proposal_id, approver=ads_lead("lead-2"))
    assert second.approved is False
    assert second.reason is not None
    assert "已批准" in second.reason or "重复" in second.reason
    assert second.proposal.status == "已批准待外部执行"
    assert second.proposal.approver_id == "lead-1"
    assert account.write_count == 0


def test_approval_of_missing_proposal_is_rejected():
    service = AdProposalService(ad_account=SimulatedAdAccount())
    result = service.approve_proposal("P-9999", approver=ads_lead())
    assert result.approved is False
    assert result.reason is not None
    assert "不存在" in result.reason
    assert result.proposal is None


def test_unauthorized_nonself_approver_leaves_pending():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BID), initiator=ads_operator()
    )
    result = service.approve_proposal(proposal.proposal_id, approver=ads_operator("other-operator"))
    assert result.approved is False
    assert result.reason is not None
    assert result.proposal is None
    assert service.get_proposal(proposal.proposal_id, reader=ads_operator()).status == "待审批"
    assert account.write_count == 0


def test_audit_records_rejected_and_granted_events_without_writes():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    initiator = make_identity("initiator", nodes=(L2_APPROVAL_NODE,))
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET), initiator=initiator
    )
    service.approve_proposal(proposal.proposal_id, approver=initiator)
    service.approve_proposal(proposal.proposal_id, approver=ads_lead())
    events = [entry.event for entry in service.audit_entries]
    assert events.count("proposal_created") == 1
    assert events.count("approval_rejected") == 1
    assert events.count("approval_granted") == 1
    assert account.write_count == 0
