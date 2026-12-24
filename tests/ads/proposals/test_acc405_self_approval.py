"""T-402 / FR-071 禁止 L2 自审（ACC-405）。

发起人与审批人为同一人时 L2 审批被拒绝；未获广告审批节点授权的
非发起人审批同样被拒绝。无审批节点权限的普通业务角色不自动获批权。
先于实现编写，首轮预期失败。
"""

from ads.proposals import (
    L2_APPROVAL_NODE,
    PROPOSAL_STATUS_PENDING,
    AdActionType,
    AdProposalService,
    SimulatedAdAccount,
)
from proposal_support import ads_lead, ads_operator, make_identity, make_proposal_request


def test_acc405_initiator_as_approver_is_rejected_even_with_node_authorization():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    self_approver = make_identity(
        "same-person",
        nodes=(L2_APPROVAL_NODE,),
    )
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET), initiator=self_approver
    )

    result = service.approve_proposal(proposal.proposal_id, approver=self_approver)

    assert result.approved is False
    assert result.reason is not None
    assert "自审" in result.reason or "发起人" in result.reason
    assert result.proposal is not None
    assert result.proposal.status == PROPOSAL_STATUS_PENDING
    assert result.proposal.approver_id is None
    assert account.write_count == 0


def test_same_identity_id_in_different_object_is_still_self_approval():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    initiator = make_identity("same-person", nodes=(L2_APPROVAL_NODE,))
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BID), initiator=initiator
    )
    duplicate_identity = make_identity("same-person", nodes=(L2_APPROVAL_NODE,))

    result = service.approve_proposal(proposal.proposal_id, approver=duplicate_identity)
    assert result.approved is False
    assert "自审" in result.reason or "发起人" in result.reason
    assert result.proposal.status == PROPOSAL_STATUS_PENDING
    assert account.write_count == 0


def test_nonself_approver_without_ads_node_is_rejected():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET), initiator=ads_operator()
    )
    plain_planner = ads_operator("another-planner")

    result = service.approve_proposal(proposal.proposal_id, approver=plain_planner)
    assert result.approved is False
    assert result.reason is not None
    assert "无权限" in result.reason or "获授权" in result.reason
    assert result.proposal is None
    assert service.get_proposal(proposal.proposal_id, reader=ads_operator()) == proposal
    assert account.write_count == 0


def test_other_approval_node_does_not_grant_ads_approval():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.NEGATIVE_KEYWORD), initiator=ads_operator()
    )
    purchase_manager = make_identity("pm-1", nodes=("purchase_manager",))

    result = service.approve_proposal(proposal.proposal_id, approver=purchase_manager)
    assert result.approved is False
    assert account.write_count == 0


def test_forged_approver_identity_is_rejected_without_writes():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET), initiator=ads_operator()
    )
    result = service.approve_proposal(
        proposal.proposal_id,
        approver={"role": "ads_manager", "identity_id": "forged", "approver_nodes": [L2_APPROVAL_NODE]},
    )
    assert result.approved is False
    assert result.reason is not None
    assert result.proposal is None
    assert service.get_proposal(proposal.proposal_id, reader=ads_operator()) == proposal
    assert service.audit_entries[-1].actor_id is None
    assert account.write_count == 0


def test_authorized_nonself_ads_lead_is_accepted():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET), initiator=ads_operator()
    )
    result = service.approve_proposal(proposal.proposal_id, approver=ads_lead())
    assert result.approved is True
    assert result.proposal.approver_id == "ads-lead"
    assert account.write_count == 0
