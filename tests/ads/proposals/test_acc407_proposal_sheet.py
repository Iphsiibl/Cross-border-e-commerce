"""T-402 / FR-072 建议单字段与边界（ACC-407）。

对「活动 A 花费上升」生成一条建议单：原因、改动、观察期、停止或回退证据
四个字段均非空，且建议单中无执行状态或执行回执字段。缺失归因与无权限
必须阻断，且不产生广告账户写入。先于实现编写，首轮预期失败。
"""

from dataclasses import fields, replace

import pytest

from access.scope import PermissionDenied
from ads.proposals import (
    L2_APPROVAL_NODE,
    AdActionType,
    AdProposalService,
    ProposalBlocked,
    ProposalInputError,
    SimulatedAdAccount,
)
from proposal_support import ads_operator, make_identity, make_proposal_request, reader


REQUIRED_FIELDS = ("why", "change", "observation_period", "stop_or_rollback_evidence")
FORBIDDEN_KEY_PARTS = ("execution", "receipt", "executed", "write_count")


def test_acc407_proposal_for_campaign_a_spend_increase_has_four_nonempty_fields():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET),
        initiator=ads_operator(),
    )

    assert proposal.question == "活动 A 花费上升"
    assert proposal.action_type is AdActionType.BUDGET
    assert proposal.action_label == "修改预算"
    assert proposal.target == "活动 A"
    for field_name in REQUIRED_FIELDS:
        value = getattr(proposal, field_name)
        assert isinstance(value, str) and value.strip(), field_name

    payload = proposal.to_dict()
    for field_name in REQUIRED_FIELDS:
        assert payload[field_name].strip()
    assert payload["status"] == "待审批"
    assert payload["level"] == "L2"
    assert payload["attribution_window_days"] == 7
    assert payload["currency"] == "USD"
    assert account.write_count == 0


def test_acc407_proposal_has_no_execution_status_or_receipt_fields():
    service = AdProposalService(ad_account=SimulatedAdAccount())
    proposal = service.create_proposal(
        make_proposal_request(AdActionType.BUDGET),
        initiator=ads_operator(),
    )

    payload = proposal.to_dict()
    for key in payload:
        lowered = key.lower()
        assert not any(part in lowered for part in FORBIDDEN_KEY_PARTS), key
        assert "执行状态" not in key
        assert "执行回执" not in key
    for item in fields(proposal):
        lowered = item.name.lower()
        assert not any(part in lowered for part in FORBIDDEN_KEY_PARTS), item.name

    assert not hasattr(proposal, "execution_status")
    assert not hasattr(proposal, "execution_receipt")
    assert not hasattr(proposal, "receipt")


@pytest.mark.parametrize("field_name", REQUIRED_FIELDS)
def test_blank_required_field_is_rejected_without_storing_proposal(field_name):
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    request = make_proposal_request(**{field_name: "   "})

    with pytest.raises(ProposalInputError) as excinfo:
        service.create_proposal(request, initiator=ads_operator())
    assert field_name in str(excinfo.value) or "不能为空" in str(excinfo.value)
    assert account.write_count == 0
    assert service.get_proposal("P-0001", reader=ads_operator()) is None
    # 失败不消耗编号，后续成功创建仍从 P-0001 开始。
    created = service.create_proposal(make_proposal_request(), initiator=ads_operator())
    assert created.proposal_id == "P-0001"


@pytest.mark.parametrize(
    "overrides",
    [
        {"attribution_window_days": None},
        {"currency": None},
        {"currency": "  "},
        {"attribution_window_days": 30},
    ],
)
def test_missing_attribution_context_blocks_proposal_creation(overrides):
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    request = make_proposal_request(**overrides)

    with pytest.raises(ProposalBlocked) as excinfo:
        service.create_proposal(request, initiator=ads_operator())
    message = str(excinfo.value)
    assert "归因窗口" in message or "币种" in message
    assert "FR-059" in message
    assert account.write_count == 0
    assert service.get_proposal("P-0001", reader=ads_operator()) is None


def test_unknown_action_type_is_rejected_as_input_error():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    with pytest.raises(ProposalInputError):
        service.create_proposal(
            make_proposal_request("delete_campaign"),
            initiator=ads_operator(),
        )
    assert account.write_count == 0


@pytest.mark.parametrize("action_type", ["bid", "budget", "negative_keyword", "修改竞价", "修改预算", "添加否定词"])
def test_action_type_accepts_code_and_chinese_label(action_type):
    service = AdProposalService(ad_account=SimulatedAdAccount())
    proposal = service.create_proposal(
        make_proposal_request(action_type), initiator=ads_operator()
    )
    assert proposal.action_type in (
        AdActionType.BID,
        AdActionType.BUDGET,
        AdActionType.NEGATIVE_KEYWORD,
    )
    assert proposal.level == "L2"


def test_blank_question_or_target_is_input_error():
    service = AdProposalService(ad_account=SimulatedAdAccount())
    for field_name in ("question", "target"):
        with pytest.raises(ProposalInputError):
            service.create_proposal(
                make_proposal_request(**{field_name: " "}),
                initiator=ads_operator(),
            )


def test_viewer_cannot_create_proposal_and_forged_identity_rejected():
    account = SimulatedAdAccount()
    service = AdProposalService(ad_account=account)
    with pytest.raises(PermissionDenied):
        service.create_proposal(make_proposal_request(), initiator=reader())
    with pytest.raises(PermissionDenied):
        service.create_proposal(
            make_proposal_request(),
            initiator={"role": "ads_manager", "identity_id": "forged"},
        )
    assert account.write_count == 0


def test_viewer_can_read_proposal_but_invalid_identity_is_rejected():
    service = AdProposalService(ad_account=SimulatedAdAccount())
    created = service.create_proposal(
        make_proposal_request(), initiator=ads_operator()
    )
    assert service.get_proposal(created.proposal_id, reader=reader()) == created
    with pytest.raises(PermissionDenied):
        service.get_proposal(created.proposal_id, reader={"role": "viewer"})


def test_proposal_with_attribution_window_14_is_accepted():
    service = AdProposalService(ad_account=SimulatedAdAccount())
    proposal = service.create_proposal(
        make_proposal_request(attribution_window_days=14, currency="USD"),
        initiator=make_identity("op-2", nodes=(L2_APPROVAL_NODE,)),
    )
    assert proposal.attribution_window_days == 14
    assert proposal.level == "L2"
