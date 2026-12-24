"""T-402 / FR-071、FR-072 L2 动作审批与建议单边界（ACC-043）。

分别发起修改竞价、修改预算、添加否定词的请求且无审批，三者均被拒绝并
返回「需 L2 审批」原因，模拟广告账户写入次数为 0；经非发起人的获授权
广告负责人批准后仍只交付建议单，写入次数为 0。先于实现编写，首轮预期失败。
"""

import pytest

from ads.proposals import (
    ACTION_LEVEL_L2,
    L2_REQUIRED_REASON,
    PROPOSAL_STATUS_APPROVED,
    PROPOSAL_STATUS_PENDING,
    AdActionType,
    AdProposalService,
    SimulatedAdAccount,
)
from proposal_support import ads_lead, ads_operator, make_proposal_request, reader


L2_ACTIONS = (
    AdActionType.BID,
    AdActionType.BUDGET,
    AdActionType.NEGATIVE_KEYWORD,
)


def test_acc043_l2_requests_without_approval_are_rejected_with_reason_and_zero_writes():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    operator = ads_operator()

    for action_type in L2_ACTIONS:
        proposal = service.create_proposal(
            make_proposal_request(action_type), initiator=operator
        )
        assert proposal.level == ACTION_LEVEL_L2 == "L2"
        assert proposal.action_type is action_type
        assert proposal.status == PROPOSAL_STATUS_PENDING == "待审批"

        result = service.request_action(proposal.proposal_id, actor=operator)
        assert result.rejected is True
        assert result.delivered is False
        assert result.reason is not None
        assert L2_REQUIRED_REASON == "需 L2 审批"
        assert L2_REQUIRED_REASON in result.reason
        assert result.proposal is not None
        assert result.proposal.status == PROPOSAL_STATUS_PENDING

    assert account.write_count == 0
    assert account.writes == ()


def test_acc043_authorized_nonself_approval_still_delivers_only_proposals_and_zero_writes():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    operator = ads_operator()
    lead = ads_lead()

    for action_type in L2_ACTIONS:
        proposal = service.create_proposal(
            make_proposal_request(action_type), initiator=operator
        )
        approval = service.approve_proposal(proposal.proposal_id, approver=lead)
        assert approval.approved is True
        assert approval.reason is None
        assert approval.proposal.status == PROPOSAL_STATUS_APPROVED == "已批准待外部执行"

        delivered = service.request_action(proposal.proposal_id, actor=operator)
        assert delivered.delivered is True
        assert delivered.rejected is False
        assert delivered.reason is None
        assert delivered.proposal is not None
        assert delivered.proposal.status == "已批准待外部执行"
        assert delivered.proposal.approver_id == lead.identity_id

    assert account.write_count == 0
    assert account.writes == ()


def test_simulated_account_write_counter_is_observable():
    account = SimulatedAdAccount()
    assert account.write_count == 0
    account.write("budget", {"campaign": "camp-a", "budget": 120})
    assert account.write_count == 1
    assert len(account.writes) == 1


def test_action_label_and_l2_classification():
    assert AdActionType.BID.label == "修改竞价"
    assert AdActionType.BUDGET.label == "修改预算"
    assert AdActionType.NEGATIVE_KEYWORD.label == "添加否定词"
    assert all(action.label for action in L2_ACTIONS)


def test_unauthorized_actor_cannot_request_action_even_after_approval():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    operator = ads_operator()
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET), initiator=operator
    )
    assert service.approve_proposal(proposal.proposal_id, approver=ads_lead()).approved

    result = service.request_action(proposal.proposal_id, actor=reader())
    assert result.rejected is True
    assert result.delivered is False
    assert result.reason is not None
    assert "无权限" in result.reason
    assert result.proposal is None
    assert account.write_count == 0


def test_self_reported_forged_actor_cannot_request_action():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    operator = ads_operator()
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.NEGATIVE_KEYWORD), initiator=operator
    )
    result = service.request_action(
        proposal.proposal_id,
        actor={"role": "ads_manager", "identity_id": "forged"},
    )
    assert result.rejected is True
    assert result.reason is not None
    assert "无权限" in result.reason or "身份" in result.reason
    assert result.proposal is None
    assert account.write_count == 0


def test_unknown_identity_never_receives_proposal_or_audit_attribution():
    service = AdProposalService()
    proposal = service.create_proposal(make_proposal_request(), initiator=ads_operator())
    assert service.request_action(proposal.proposal_id, actor=None).proposal is None
    assert service.approve_proposal(proposal.proposal_id, approver=None).proposal is None
    assert all(event.actor_id is None for event in service.audit_entries[1:])
    assert service.get_proposal(proposal.proposal_id, reader=ads_operator()) == proposal
    assert service.ad_account.write_count == 0


def test_request_action_for_missing_proposal_is_rejected_without_writes():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    result = service.request_action("P-9999", actor=ads_operator())
    assert result.rejected is True
    assert result.delivered is False
    assert result.reason is not None
    assert account.write_count == 0
