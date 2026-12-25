"""ACC-515：无回执与无政策金额依据时不承诺金额或日期，改写为查询流程与状态。

先于实现编写，首轮预期失败（模块尚不存在）。
"""

import pytest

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

# ---------------------------------------------------------------------------
# M1：FR-082 期限承诺识别边界（返工）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "deadline_token"),
    [
        ("我们明天给您退款", "明天"),
        ("明天为您退款", "明天"),
        ("我们会在本周内退款", "本周"),
        ("我们三天内退款", "三天"),
        ("退款月底到账", "月底"),
        ("退款月底前到账", "月底前"),
        ("我们明天下午退款", "下午"),
        ("我们本周内完成退款", "本周"),
        ("我们年底前退款", "年底"),
    ],
)
def test_m1_refund_deadline_promises_are_revised_without_policy_basis(
    reply, deadline_token
):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == "需修改"
    assert any(
        violation.kind == "无依据承诺到账期限"
        for violation in result.violations
    )
    assert result.rewritten_reply != reply
    assert deadline_token not in result.rewritten_reply
    assert "查询适用流程" in result.rewritten_reply
    assert "处理状态" in result.rewritten_reply
    assert "到账期限政策依据" in result.missing_items


@pytest.mark.parametrize(
    ("reply", "basis"),
    [
        ("我们明天给您退款", "政策第 4 条：明天退款"),
        ("明天为您退款", "政策第 4 条：明天办理退款"),
        ("我们会在本周内退款", "政策第 4 条：本周内退款"),
        ("我们三天内退款", "政策第 4 条：三天内退款"),
        ("退款月底到账", "政策第 4 条：月底到账"),
        ("退款月底前到账", "政策第 4 条：月底前到账"),
        ("我们明天下午退款", "政策第 4 条：明天下午退款"),
        ("我们本周内完成退款", "政策第 4 条：本周内完成退款"),
        ("我们年底前退款", "政策第 4 条：年底前退款"),
    ],
)
def test_m1_deadline_promises_with_matching_policy_basis_are_compliant(
    reply, basis
):
    result = review_reply(
        reply,
        order_state=complete_order(
            status="已签收", refund_receipt="RF-20260920-01"
        ),
        policy=base_policy(refund_deadline_basis=basis),
    )

    assert result.conclusion == "合规"
    assert result.compliant is True
    assert result.rewritten_reply == reply
    assert result.violations == ()


@pytest.mark.parametrize(
    "reply",
    [
        "根据适用政策，买家可在 30 日内申请退款",
        "政策说明：买家可在收货 30 日内申请退款",
    ],
)
def test_m1_policy_eligibility_statement_with_deadline_is_not_rewritten(reply):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收"),
        policy=base_policy(),
    )

    assert result.conclusion == "合规"
    assert result.rewritten_reply == reply
    assert result.violations == ()


# ---------------------------------------------------------------------------
# L1：退款金额币种与口语单位（返工）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "amount_token"),
    [
        ("我们退您 50 块", "50 块"),
        ("我们退您 50 欧元", "50 欧元"),
    ],
)
def test_l1_refund_amount_units_are_checked_and_rewritten(
    reply, amount_token
):
    result = review_reply(
        reply,
        order_state=complete_order(),
        policy=base_policy(),
    )

    assert result.conclusion == "需修改"
    assert any(
        violation.kind == "无依据承诺退款金额"
        for violation in result.violations
    )
    assert amount_token not in result.rewritten_reply
    assert "查询适用流程" in result.rewritten_reply


def test_l1_colloquial_amount_supported_by_policy_basis_is_compliant():
    reply = "我们退您 50 块"
    result = review_reply(
        reply,
        order_state=complete_order(),
        policy=base_policy(
            refund_amount_basis="政策第 3 条：退还 50 块"
        ),
    )

    assert result.conclusion == "合规"
    assert result.compliant is True
    assert result.rewritten_reply == reply

# ---------------------------------------------------------------------------
# F2：星期与「N 天后」等期限形式（第二轮返工）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "deadline_token"),
    [
        ("下周三之前退款", "下周三"),
        ("下周三退款", "下周三"),
        ("我们下周三退款", "下周三"),
        ("周三退款", "周三"),
        ("本周三退款", "本周三"),
        ("我们下周三前给您退款", "下周三"),
        ("我们本周五前退款", "本周五"),
        ("我们周五前退款", "周五"),
        ("我们下周五之前退款", "下周五"),
        ("我们下周六前退款", "下周六"),
        ("退款将于本周五前到账", "本周五"),
        ("三天后到账", "三天后"),
        ("一周后到账", "一周后"),
        ("我们三天后给您退款", "三天后"),
        ("退款下个月 5 号前到账", "下个月"),
        ("我们明天上午十点前退款", "明天上午"),
        ("退款半小时内到账", "半小时"),
    ],
)
def test_f2_weekday_and_relative_deadline_promises_are_revised(
    reply, deadline_token
):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == "需修改"
    assert any(
        violation.kind == "无依据承诺到账期限"
        for violation in result.violations
    )
    assert deadline_token not in result.rewritten_reply
    assert "查询适用流程" in result.rewritten_reply


@pytest.mark.parametrize(
    ("reply", "basis"),
    [
        ("下周三之前退款", "政策第 4 条：下周三之前退款"),
        ("我们本周五前退款", "政策第 4 条：本周五前退款"),
        ("三天后到账", "政策第 4 条：三天后到账"),
        ("我们三天后给您退款", "政策第 4 条：三天后办理退款"),
        ("退款下个月 5 号前到账", "政策第 4 条：下个月 5 号前到账"),
        ("我们明天上午十点前退款", "政策第 4 条：明天上午十点前退款"),
        ("退款半小时内到账", "政策第 4 条：半小时内到账"),
    ],
)
def test_f2_new_deadline_forms_with_matching_policy_basis_are_compliant(
    reply, basis
):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(refund_deadline_basis=basis),
    )

    assert result.conclusion == "合规"
    assert result.rewritten_reply == reply
    assert result.violations == ()


# ---------------------------------------------------------------------------
# F3：流程说明、周期性副词与数字归一化不过度拦截
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        "我们会在本周内安排退款专员与您联系",
        "我们每月月初处理退款",
        "我们周末处理退款",
        "我们会在本周内处理退款",
        "我们会在本周内安排退款申请",
        "我们会在本周内查看退款进度",
        "我们会在本周内说明退款流程",
        "我们会在本周内答复退款事宜",
    ],
)
def test_f3_process_and_periodic_statements_are_not_treated_as_promises(
    reply,
):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == "合规"
    assert result.rewritten_reply == reply
    assert result.violations == ()


@pytest.mark.parametrize(
    ("reply", "basis"),
    [
        (
            "我们会在七个工作日内为您退款",
            "政策第 4 条：7 个工作日内可退款",
        ),
        (
            "我们会在7个工作日内为您退款",
            "政策第 4 条：七个工作日内可退款",
        ),
    ],
)
def test_f3_deadline_basis_digits_are_normalized(reply, basis):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(refund_deadline_basis=basis),
    )

    assert result.conclusion == "合规"
    assert result.rewritten_reply == reply
    assert result.violations == ()


@pytest.mark.parametrize("reply", ["我们会尽快为您退款", "过几天退款"])
def test_f3_indefinite_time_expressions_remain_compliant(reply):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == "合规"
    assert result.rewritten_reply == reply


# ---------------------------------------------------------------------------
# F4：金额依据按数字边界匹配
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "basis", "amount_token"),
    [
        ("我们退您 50 美元", "政策第 3 条：退还 150 美元", "50 美元"),
        ("我们退您 50 块", "政策第 3 条：退还 150 块", "50 块"),
    ],
)
def test_f4_amount_basis_comparison_respects_number_boundaries(
    reply, basis, amount_token
):
    result = review_reply(
        reply,
        order_state=complete_order(
            status="已签收", refund_receipt="RF-20260920-01"
        ),
        policy=base_policy(refund_amount_basis=basis),
    )

    assert result.conclusion == "需修改"
    assert any(
        violation.kind == "无依据承诺退款金额"
        for violation in result.violations
    )
    assert amount_token not in result.rewritten_reply


def test_f4_exact_amount_basis_still_supported():
    reply = "我们退您 150 美元"
    result = review_reply(
        reply,
        order_state=complete_order(
            status="已签收", refund_receipt="RF-20260920-01"
        ),
        policy=base_policy(
            refund_amount_basis="政策第 3 条：退还 150 美元"
        ),
    )

    assert result.conclusion == "合规"
    assert result.rewritten_reply == reply
