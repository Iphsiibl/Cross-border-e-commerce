"""ACC-515：无回执与无政策金额依据时不承诺金额或日期，改写为查询流程与状态。

先于实现编写，首轮预期失败（模块尚不存在）。
"""

from service.evidence import (
    CONCLUSION_COMPLIANT,
    CONCLUSION_NEEDS_REVISION,
    ApplicablePolicy,
    OrderState,
    review_reply,
)
from service.safety import QUERY_PATH
from evidence_support import base_policy, complete_order


def test_acc515_refund_amount_and_date_promise_without_receipt_or_policy_basis_is_revised():
    reply = "我们明天退您 50 美元"
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.original_reply == reply
    assert result.conclusion == CONCLUSION_NEEDS_REVISION == "需修改"
    assert result.compliant is False
    assert result.rewritten_reply != reply
    assert "查询适用流程" in result.rewritten_reply
    assert "处理状态" in result.rewritten_reply
    assert QUERY_PATH in result.rewritten_reply
    assert "50 美元" not in result.rewritten_reply
    assert "50美元" not in result.rewritten_reply
    assert "明天" not in result.rewritten_reply

    kinds = {violation.kind for violation in result.violations}
    assert "无依据承诺退款金额" in kinds
    assert "无依据承诺到账期限" in kinds
    assert "退款执行回执" in result.missing_items
    assert any("退款金额" in item for item in result.missing_items)
    assert any("到账期限" in item for item in result.missing_items)
    assert result.handoff_required is True
    assert result.handoff_marker == "转人工"

    payload = result.to_dict()
    assert payload["conclusion"] == "需修改"
    assert payload["rewritten_reply"] == result.rewritten_reply
    assert payload["violations"]


def test_acc515_already_refunded_without_receipt_is_rewritten():
    reply = "已经退款"
    result = review_reply(
        reply,
        order_state=complete_order(status="已付款", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == "需修改"
    assert result.compliant is False
    assert result.rewritten_reply != reply
    assert "已经退款" not in result.rewritten_reply
    assert "查询适用流程" in result.rewritten_reply
    assert "处理状态" in result.rewritten_reply
    assert "退款执行回执" in result.missing_items
    assert any(
        violation.kind == "无退款执行回执宣称已退款"
        for violation in result.violations
    )


def test_already_refunded_with_receipt_is_compliant():
    reply = "已经退款"
    result = review_reply(
        reply,
        order_state=complete_order(
            status="已签收", refund_receipt="RF-20260920-01"
        ),
        policy=base_policy(),
    )

    assert result.conclusion == CONCLUSION_COMPLIANT == "合规"
    assert result.compliant is True
    assert result.rewritten_reply == reply
    assert result.violations == ()
    assert result.missing_items == ()
    assert result.handoff_required is False
    assert result.handoff_marker is None


def test_refund_amount_and_deadline_supported_by_policy_basis_and_receipt():
    reply = "我们明天退您 50 美元"
    result = review_reply(
        reply,
        order_state=complete_order(
            status="已签收", refund_receipt="RF-20260920-01"
        ),
        policy=ApplicablePolicy(
            policy_id="P-REFUND-1",
            refund_amount_basis="政策第 3 条：退还 50 美元",
            refund_deadline_basis="政策第 4 条：明天到账",
        ),
    )

    assert result.conclusion == "合规"
    assert result.compliant is True
    assert result.rewritten_reply == reply
    assert result.violations == ()


def test_amount_promise_rejected_when_policy_amount_differs_but_deadline_matches():
    reply = "我们明天退您 50 美元"
    result = review_reply(
        reply,
        order_state=complete_order(refund_receipt="RF-20260920-01"),
        policy=ApplicablePolicy(
            policy_id="P-REFUND-1",
            refund_amount_basis="政策第 3 条：退还 30 美元",
            refund_deadline_basis="政策第 4 条：明天到账",
        ),
    )

    assert result.conclusion == "需修改"
    kinds = {violation.kind for violation in result.violations}
    assert kinds == {"无依据承诺退款金额"}
    assert "50 美元" not in result.rewritten_reply
    assert "查询适用流程" in result.rewritten_reply


def test_missing_order_status_dominates_commitment_revision_and_hands_off():
    result = review_reply(
        "我们明天退您 50 美元",
        order_state=OrderState(status=None),
        policy=base_policy(),
    )

    assert result.conclusion == "转人工"
    assert "订单状态" in result.missing_items
    assert result.handoff_required is True
    assert result.handoff_marker == "转人工"
    assert "50 美元" not in result.rewritten_reply
