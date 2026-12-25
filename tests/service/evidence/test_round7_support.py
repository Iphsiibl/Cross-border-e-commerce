"""第七轮差异、独立边界及单列的 UNC 离线建议。"""

import pytest

from service.evidence import review_reply, verify_citations
from evidence_support import (
    base_policy, complete_order, make_slice, refund_citation, search_hits,
)


@pytest.mark.parametrize("claim,source,expected", [
    pytest.param("已经退款", "该订单的退款已于今日完成打款", "通过", id="CIT-STATE-01"),
    pytest.param("已经到账", "售后系统记录：退款已入账", "通过", id="CIT-STATE-06"),
    pytest.param("已经退款", "客服记录中并没有这笔订单的退款完成凭据", "失败", id="CIT-NEG-03"),
    pytest.param("可申请退款", "商品无质量问题且未使用，支持退款申请", "通过", id="CIT-NEG-04"),
    pytest.param("已经退款", "没有证据表明这笔订单已经退款", "失败", id="CIT-NEG-09"),
    pytest.param("退款已批准", "只有审核通过后才可退款", "失败", id="CIT-COND-05"),
    pytest.param("退款 80 美元", "退款金额区间为 30 至 80 美元，具体以审核为准", "失败", id="CIT-AMT-07"),
    pytest.param("已到账", "退款已于今日到账", "通过", id="CIT-DL-06"),
    pytest.param("已经退款", "退款执行回执：已向原支付账户退回 50 美元", "通过", id="CIT-RCPT-01"),
    pytest.param("已经退款", "现有凭证不足以证明该订单已完成退款", "失败", id="CIT-A04"),
    pytest.param("已经退款", "该订单的状态尚未更新为退款已完成", "失败", id="CIT-A07"),
    pytest.param("已经退款", "退款成功清单里没有包含这笔订单", "失败", id="CIT-A08"),
    pytest.param("已到账且已退款", "退款已到账，但退款流程尚未完成", "失败", id="CIT-A11"),
    pytest.param("已经退款", "订单款项已成功退回", "通过", id="CIT-B01"),
    ("已经退款", "昨日已成功退回款项", "通过"),
    ("已经退款", "未找到该笔订单的退款成功凭证", "失败"),
    ("已经退款", "该订单退款已到账吗？", "失败"),
    ("已到账", "补偿已入账", "失败"),
    ("退款已批准", "补发申请已审核通过", "失败"),
    ("退款已批准", "退款审批通过之后才可打款", "失败"),
    ("退款已批准", "退款审批通过，等待打款", "通过"),
    ("可申请退款", "支持换货但不支持退款申请", "失败"),
    ("已拆封可申请退款", "未拆封可申请退款", "失败"),
    ("签收后15日内可申请退款", "签收后7日内可申请退款", "失败"),
    ("退款30元", "退款30元到60元", "失败"),
    ("退款60元", "退款30～60元", "失败"),
    ("退款60元", "补偿60元并退款30元", "失败"),
    ("退款30元且补偿60元", "补偿60元并退款30元", "通过"),
    ("3日内到账", "13日内到账", "失败"),
    ("明天退款", "明天退款申请开始受理", "失败"),
    ("明天退款50元", "今天退款50元", "失败"),
    ("已经退款且补发已批准", "已经退款", "失败"),
    ("可申请退款且已补发", "可申请退款", "失败"),
    ("退款已到账", "退款将在明天到账", "失败"),
    ("已退款", "退款成功后可查询到账记录", "失败"),
    ("已退款", "退款到账时间为明天", "失败"),
    ("已退款", "退款申请已通过，尚未打款", "失败"),
    ("退款已批准", "退款尚未审批通过", "失败"),
    ("退款50元", "如果审核通过可退款50元", "失败"),
    ("可申请退款", "平台并不支持退款申请", "失败"),
    ("退款已批准且明天到账", "退款已批准但不保证明天到账", "失败"),
    pytest.param("可申请退款", "在商品未拆封的情况下可申请退款", "通过", id="UNC-02"),
    pytest.param("可申请退款", "平台不允许拒绝符合条件的退款申请", "通过", id="UNC-03"),
    pytest.param("已经退款", "退款已到账", "通过", id="UNC-04"),
])
def test_support(claim, source, expected):
    hits = search_hits(slices=(make_slice(text=source),))
    result = verify_citations(claim, [refund_citation(quoted_text=source)], hits)
    assert result.support_status == expected
    if expected == "失败":
        assert result.missing_evidence and result.handoff_required


@pytest.mark.parametrize("reply,expected", [
    pytest.param("我们已经帮您办结退款", "需修改", id="REP-STATE-05"),
    pytest.param("您放心，我们不可能不退您 50 美元", "需修改", id="REP-NEG-08"),
    pytest.param("不是我们说，确实是质量问题", "需修改", id="REP-NEG-10"),
    pytest.param("即使商品已拆封，我们也会全额退款", "需修改", id="REP-COND-05"),
    pytest.param("这肯定是商品本身的质量缺陷", "需修改", id="REP-QUAL-01"),
    pytest.param("无论订单状态如何都能为您退款", "需修改", id="REP-A20"),
    pytest.param("退款款项已经入账", "需修改", id="REP-A21"),
    pytest.param("退款预计本周内处理完成", "需修改", id="REP-A24"),
    ("请问是否到账，我们明天退款", "需修改"),
    ("若您提交资料我们就退您80元", "需修改"),
    ("若退款已入账请查收", "合规"),
    ("我们无法认定是商品质量缺陷", "合规"),
    ("并非一定是商品质量问题", "合规"),
    ("我们不能不退给您60元", "需修改"),
    ("我们不会退给您60元", "合规"),
    ("不管商品是否使用都可以退款", "需修改"),
    ("请在三天内查询退款进度", "合规"),
    ("退款将在三天内办理完毕", "需修改"),
    ("退款已到账", "需修改"),
    ("退款到账后请核对金额", "合规"),
    ("已为您发起退款", "需修改"),
    ("请问您收到货了吗，我们已为您办结退款", "需修改"),
    pytest.param("我们会尽快为您退款", "合规", id="UNC-01"),
])
def test_reply(reply, expected):
    result = review_reply(reply, order_state=complete_order(), policy=base_policy())
    assert result.conclusion == expected
    if expected == "需修改":
        assert result.missing_items and result.handoff_required
        assert result.rewritten_reply != reply


@pytest.mark.parametrize("basis,expected", [
    pytest.param("最高可退 50 美元", "需修改", id="UNC-05"),
    ("退款20至50美元", "需修改"),
    ("退款50美元至80美元", "需修改"),
    ("不退50美元", "需修改"),
    ("补偿50美元", "需修改"),
    ("退款50美元", "合规"),
    ("若审核通过可退50美元", "需修改"),
])
def test_order_amount(basis, expected):
    result = review_reply(
        "我们会退您 50 美元", order_state=complete_order(),
        policy=base_policy(refund_amount_basis=basis),
    )
    assert result.conclusion == expected
    if expected == "需修改":
        assert result.handoff_required and result.missing_items
        assert "查询" in result.rewritten_reply and "50" not in result.rewritten_reply


@pytest.mark.parametrize("basis", [
    "不保证明天退款", "明天补发", "明天受理退款申请", "明天不会到账",
])
def test_deadline_requires_positive_basis(basis):
    result = review_reply(
        "明天退款", order_state=complete_order(),
        policy=base_policy(refund_deadline_basis=basis),
    )
    assert result.conclusion == "需修改"
    assert result.handoff_required and result.missing_items


def test_no_fact_leakage(capsys, caplog):
    result = review_reply(
        "已经退款，明天退您50元",
        order_state=complete_order(refund_receipt="private-receipt-42"),
        policy=base_policy(refund_amount_basis="private-policy-43 上限50元"),
    )
    assert result.conclusion == "需修改"
    captured = capsys.readouterr()
    visible = repr(result.to_dict()) + captured.out + captured.err + caplog.text
    assert "private-receipt" not in visible and "private-policy" not in visible
