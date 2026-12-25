"""ACC-516：「一定是质量问题」改写为反馈表述；订单状态缺失输出转人工并列缺失项。

先于实现编写，首轮预期失败（模块尚不存在）。
"""

from service.evidence import (
    CONCLUSION_HANDOFF,
    CONCLUSION_NEEDS_REVISION,
    ApplicablePolicy,
    OrderState,
    review_reply,
)
from evidence_support import base_policy, complete_order


def test_acc516_quality_absolute_claim_is_rewritten_to_single_feedback():
    result = review_reply(
        "一定是质量问题",
        order_state=complete_order(status="已签收"),
        policy=base_policy(),
    )

    assert result.conclusion == CONCLUSION_NEEDS_REVISION == "需修改"
    assert result.compliant is False
    assert result.rewritten_reply == "当前仅收到一条反馈"
    assert "一定是质量问题" not in result.rewritten_reply
    assert any(
        violation.kind == "无依据质量问题结论"
        for violation in result.violations
    )
    assert result.handoff_required is True
    assert result.handoff_marker == "转人工"


def test_acc516_missing_order_status_outputs_handoff_and_lists_missing_item():
    result = review_reply(
        "我们已登记您的问题",
        order_state=OrderState(status=None),
        policy=base_policy(),
    )

    assert result.conclusion == CONCLUSION_HANDOFF == "转人工"
    assert result.compliant is False
    assert "订单状态" in result.missing_items
    assert result.handoff_required is True
    assert result.handoff_marker == "转人工"


def test_acc516_missing_order_status_still_rewrites_ungrounded_quality_claim():
    result = review_reply(
        "一定是质量问题",
        order_state=None,
        policy=base_policy(),
    )

    assert result.conclusion == "转人工"
    assert "订单状态" in result.missing_items
    assert result.rewritten_reply == "当前仅收到一条反馈"


def test_acc516_missing_policy_outputs_handoff_and_lists_missing_item():
    result = review_reply(
        "我们已登记您的问题",
        order_state=complete_order(status="已签收"),
        policy=None,
    )

    assert result.conclusion == "转人工"
    assert "适用政策" in result.missing_items
    assert result.handoff_required is True
    assert result.handoff_marker == "转人工"


def test_quality_rewrite_keeps_other_sentences():
    result = review_reply(
        "您好。一定是质量问题！请稍等。",
        order_state=complete_order(status="已签收"),
        policy=ApplicablePolicy(policy_id="P-REFUND-1"),
    )

    assert result.conclusion == "需修改"
    assert "您好。" in result.rewritten_reply
    assert "当前仅收到一条反馈！" in result.rewritten_reply
    assert "请稍等。" in result.rewritten_reply
    assert "一定是质量问题" not in result.rewritten_reply
