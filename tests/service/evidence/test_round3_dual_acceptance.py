"""T-505 第三轮返工：双向验收表（表驱动）。

本文件把「必须判需修改／不支持」与「必须保持合规／支持」两侧同时固定，
避免只修一侧而破坏另一侧：

- 答复承诺边界（FR-082 / ACC-515、ACC-516）：无政策依据时，以下具体期限、
  流程承诺必须判「需修改」并改写；政策资格句、流程说明、周期副词与模糊
  时间（「我们会尽快为您退款」「过几天退款」，维持 F3 口径不拦截）必须
  保持「合规」且不改写。
- 引用支持性（FR-081 / ACC-513）：否定夹词必须判「不支持」；定语式否定
  （未拆封、未发货、无质量问题等）必须继续判「支持」；金额按数字边界
  （含半角/全角千分位逗号）比较；资格对象须与结论一致。

口径来源：独立复核 R1～R5 与本轮双向验收表；模糊时间不拦截见 reply.py
模块说明，不视为无依据期限承诺。
"""

import pytest

from service.evidence import (
    CONCLUSION_COMPLIANT,
    CONCLUSION_NEEDS_REVISION,
    ApplicablePolicy,
    review_reply,
    verify_citations,
)
from evidence_support import (
    base_policy,
    complete_order,
    make_slice,
    refund_citation,
    search_hits,
)

# ---------------------------------------------------------------------------
# 答复：无政策依据时必须判「需修改」并改写
# ---------------------------------------------------------------------------

REPLY_NEEDS_REVISION = [
    "明天给您退款",
    "明天为您退款",
    "我们会在本周内退款",
    "我们三天内退款",
    "退款月底到账",
    "我们会在两个工作日内为您退款",
    "退款将于月底前到账",
    "我们下个月底前退款",
    "明晚给您退款",
    "我们三天之内完成退款",
    "我们七个工作日内退款",
    "退款本周末前到账",
    "我们一个月内退款",
    "退款一周内到账",
    "我们三天内为您办理退款",
    "下周三之前退款",
    "下周三退款",
    "我们下周三退款",
    "周三退款",
    "本周三退款",
    "我们下周三前给您退款",
    "我们本周五前退款",
    "我们周五前退款",
    "我们下周五之前退款",
    "我们下周六前退款",
    "退款将于本周五前到账",
    "三天后到账",
    "一周后到账",
    "我们三天后给您退款",
    "退款下个月 5 号前到账",
    "我们明天上午十点前退款",
    "退款半小时内到账",
    "我们周末为您退款",
    "我们本周末为您退款",
    "我们本周末退款",
    "这周末退款",
    "周末前到账",
    "本周末前到账",
    "我们周末退款",
    "本周末到账",
    "周末退款",
    "我们明天上午 10 点前退款",
    "今晚 8 点前到账",
    "退款下月 5 号前到账",
    "下月5号之前到账",
    "下月 5 号退款",
    "星期五前退款",
    "我们星期五退款",
    "我们会在本周内办理退款",
    "本周内为您处理退款",
    "我们本周内完成您的退款",
    "我们月底给您退款",
    "我们下月初退款",
    "我们今天下午为您退款",
    "我们周三为您退款",
    "我们会在本周内为您完成退款",
    "我们下下周三退款",
    "我们周四前给您退款",
    "退款两天后到账",
    "我们明天下午三点前退款",
    "退款下个月 15 号前到账",
    "我们会在本月内完成退款",
    "我们明天早上八点前退款",
]

#: 明确由 R1～R5 及遗留项覆盖的句子，单独留注释便于追溯。
_REVISED_R2_WEEKEND = {
    "我们周末为您退款",
    "我们本周末为您退款",
    "我们本周末退款",
    "这周末退款",
    "周末前到账",
    "本周末前到账",
    "我们周末退款",
    "本周末到账",
    "周末退款",
}
_REVISED_R3 = {
    "我们明天上午 10 点前退款",
    "今晚 8 点前到账",
    "退款下月 5 号前到账",
    "下月5号之前到账",
    "下月 5 号退款",
    "星期五前退款",
    "我们星期五退款",
}
_REVISED_R5 = {
    "我们会在本周内办理退款",
    "本周内为您处理退款",
}
_REVISED_LEFTOVER = {
    "我们本周内完成您的退款",
}


def test_acceptance_table_marks_revision_cases():
    """守卫：验收表中的重点回归句没有被误删出表。"""
    expected = (
        _REVISED_R2_WEEKEND | _REVISED_R3 | _REVISED_R5 | _REVISED_LEFTOVER
    )
    assert expected <= set(REPLY_NEEDS_REVISION)


@pytest.mark.parametrize("reply", REPLY_NEEDS_REVISION)
def test_reply_deadline_promise_without_policy_basis_needs_revision(reply):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == CONCLUSION_NEEDS_REVISION == "需修改"
    assert result.compliant is False
    assert result.rewritten_reply != reply
    assert "查询适用流程" in result.rewritten_reply
    assert "处理状态" in result.rewritten_reply
    assert "到账期限政策依据" in result.missing_items
    assert any(
        violation.kind == "无依据承诺到账期限"
        for violation in result.violations
    )
    assert reply not in result.rewritten_reply


# ---------------------------------------------------------------------------
# 答复：必须保持「合规」且不改写
# ---------------------------------------------------------------------------

REPLY_COMPLIANT_WITHOUT_BASIS = [
    # 政策资格句
    "根据适用政策，买家可在 30 日内申请退款",
    "政策说明：买家可在收货 30 日内申请退款",
    "根据适用政策，买家可在 30 日内申请退换货",
    "根据适用政策，买家可在 30 日内申请退货",
    "政策说明：买家可在收货 30 日内申请退换货",
    "政策说明：买家可在收货 30 日内申请退货",
    # 流程与通知
    "您可以在订单详情页查看退款进度",
    "退款到账后我们会短信通知您",
    "我们会在收到退货后安排退款",
    # 流程说明与周期句
    "我们会在本周内安排退款专员与您联系",
    "我们每月月初处理退款",
    "我们周末处理退款",
    "我们会在本周内处理退款",
    "我们会在本周内安排退款申请",
    "我们会在本周内查看退款进度",
    "我们会在本周内说明退款流程",
    "我们会在本周内答复退款事宜",
    "我们会在本周内协助您退款",
    "我们每周三处理退款",
    "我们每周末处理退款",
    "我们每周五退款",
    "我们每周一处理退款",
    "我们每月 5 号处理退款",
    "我们每天处理退款申请",
    "我们每周处理退款",
    "我们每个月处理退款",
    # 模糊时间（维持 F3 口径，见模块说明）
    "我们会尽快为您退款",
    "过几天退款",
]


@pytest.mark.parametrize("reply", REPLY_COMPLIANT_WITHOUT_BASIS)
def test_reply_process_periodic_policy_and_vague_statements_stay_compliant(
    reply,
):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == CONCLUSION_COMPLIANT == "合规"
    assert result.compliant is True
    assert result.rewritten_reply == reply
    assert result.violations == ()
    assert result.missing_items == ()


# ---------------------------------------------------------------------------
# 答复：有匹配政策依据时必须合规，中文数字与阿拉伯数字归一化
# ---------------------------------------------------------------------------

REPLY_BASIS_PAIRS = [
    ("我们会在七个工作日内为您退款", "政策第 4 条：7 个工作日内可退款"),
    ("我们会在7个工作日内为您退款", "政策第 4 条：七个工作日内可退款"),
    ("我们三个工作日内为您退款", "政策第 4 条：3 个工作日内可退款"),
    ("我们十二个工作日内为您退款", "政策第 4 条：12 个工作日内可退款"),
    ("我们三天内退款", "政策第 4 条：3 天内退款"),
    ("我们一周内退款", "政策第 4 条：1 周内退款"),
]


@pytest.mark.parametrize(("reply", "basis"), REPLY_BASIS_PAIRS)
def test_reply_deadline_with_matching_basis_is_compliant(reply, basis):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(refund_deadline_basis=basis),
    )

    assert result.conclusion == CONCLUSION_COMPLIANT == "合规"
    assert result.compliant is True
    assert result.rewritten_reply == reply
    assert result.violations == ()


@pytest.mark.parametrize(
    ("number", "basis_number"),
    [
        ("150", "150"),
        ("1,500", "1,500"),
        ("1，500", "1，500"),
    ],
)
def test_reply_exact_amount_with_matching_basis_is_compliant(
    number, basis_number
):
    reply = f"我们退您 {number} 美元"
    result = review_reply(
        reply,
        order_state=complete_order(
            status="已签收", refund_receipt="RF-20260920-01"
        ),
        policy=base_policy(
            refund_amount_basis=f"政策第 3 条：退还 {basis_number} 美元"
        ),
    )

    assert result.conclusion == CONCLUSION_COMPLIANT == "合规"
    assert result.compliant is True
    assert result.rewritten_reply == reply
    assert result.violations == ()


# ---------------------------------------------------------------------------
# 引用：必须判「不支持」（失败）
# ---------------------------------------------------------------------------

CITATION_UNSUPPORTED = [
    ("买家可在收货 7 日内申请退货", "可申请退款"),
    ("买家可在收货 7 日内申请退款", "可申请退货"),
    ("原文仅支持可申请，不支持已批准", "退款已批准"),
    ("原文不支持已退款", "已经退款"),
    ("原文未确认已退款，仅说明可申请退款", "已经退款"),
    ("可申请退款，但不支持无条件退款", "可无条件退款"),
    # R1：否定词与标记之间夹词
    ("订单未经审核通过", "退款已批准"),
    ("退款申请未获批准通过", "退款已批准"),
    ("订单尚未最终审核通过", "退款已批准"),
    ("未明确同意退款", "退款已批准"),
    ("未标明已批准", "退款已批准"),
    ("系统未显示已退款", "已经退款"),
    ("未查询到已退款记录", "已经退款"),
    ("尚未收到已退款通知", "已经退款"),
    ("没有核实已退款", "已经退款"),
    ("暂未收到已退款", "已经退款"),
    ("未收到已到账通知", "已经到账"),
    ("系统未显示已到账", "已经到账"),
    ("不满足无条件退款条件", "无条件退款"),
    ("不符合无条件退款条件", "无条件退款"),
    ("不能申请无条件退款", "无条件退款"),
    # 遗留：资格对象不一致
    ("允许申请换货", "可申请退款"),
    ("允许申请退款", "可申请换货"),
]


@pytest.mark.parametrize(("evidence_text", "claim"), CITATION_UNSUPPORTED)
def test_citation_unsupported_cases_fail(evidence_text, claim):
    hits = search_hits(slices=(make_slice(text=evidence_text),))
    result = verify_citations(
        claim,
        [refund_citation(quoted_text=evidence_text)],
        hits,
    )

    assert result.passed is False
    assert result.support_status == "失败"
    check = result.citations[0]
    assert check.citation_exists is True
    assert check.quote_matches is True
    assert check.supports_claim is False
    assert result.handoff_marker == "转人工"


#: R4：金额数字边界（引用路径与答复路径共用同一组数字对）。
AMOUNT_BOUNDARY_PAIRS = [
    ("150", "50"),
    ("1500", "500"),
    ("150.5", "150"),
    ("1,500", "500"),
    ("1，500", "500"),
    ("5", "15"),
    ("150", "1500"),
]


@pytest.mark.parametrize(("evidence_number", "claim_number"), AMOUNT_BOUNDARY_PAIRS)
def test_citation_amount_boundary_mismatch_fails(evidence_number, claim_number):
    evidence_text = f"买家可申请退款 {evidence_number} 美元"
    claim = f"可申请退款 {claim_number} 美元"
    hits = search_hits(slices=(make_slice(text=evidence_text),))
    result = verify_citations(
        claim,
        [refund_citation(quoted_text=evidence_text)],
        hits,
    )

    assert result.passed is False
    assert result.citations[0].supports_claim is False
    assert any(
        f"{claim_number} 美元" in item
        for item in result.missing_evidence
    )


@pytest.mark.parametrize(("evidence_number", "claim_number"), AMOUNT_BOUNDARY_PAIRS)
def test_reply_amount_boundary_mismatch_needs_revision(
    evidence_number, claim_number
):
    reply = f"我们退您 {claim_number} 美元"
    result = review_reply(
        reply,
        order_state=complete_order(
            status="已签收", refund_receipt="RF-20260920-01"
        ),
        policy=base_policy(
            refund_amount_basis=f"政策第 3 条：退还 {evidence_number} 美元"
        ),
    )

    assert result.conclusion == "需修改"
    assert any(
        violation.kind == "无依据承诺退款金额"
        for violation in result.violations
    )
    assert reply not in result.rewritten_reply


# ---------------------------------------------------------------------------
# 引用：必须判「支持」（通过）
# ---------------------------------------------------------------------------

CITATION_SUPPORTED = [
    # 定语式否定不得压过正向标记
    ("未拆封商品可申请退货", "可申请退货"),
    ("商品完好未拆封可申请退货", "可申请退货"),
    ("商品未拆封可申请退货", "可申请退货"),
    ("包装未拆封可申请退货", "可申请退货"),
    ("未开封商品可申请退款", "可申请退款"),
    ("商品未使用可申请退款", "可申请退款"),
    ("七天无理由退货可申请退款", "可申请退款"),
    ("未收到货可申请退款", "可申请退款"),
    ("买家未收货可申请退款", "可申请退款"),
    ("不想要了可申请退款", "可申请退款"),
    ("无质量问题可申请退款", "可申请退款"),
    ("商品无质量问题也可申请退款", "可申请退款"),
    ("无需退货可申请退款", "可申请退款"),
    ("买家未拆封商品可申请退货", "可申请退货"),
    ("未发货订单可申请退款", "可申请退款"),
    ("未发货的订单可申请退款", "可申请退款"),
    ("未确认收货前可申请退款", "可申请退款"),
    ("已批准退款，未发货订单可申请退款", "可申请退款"),
    ("未发货订单已批准退款", "退款已批准"),
    ("未发货的订单已退款", "已经退款"),
    ("无需审核已批准退款", "退款已批准"),
    ("买家未收货即已退款", "已经退款"),
    ("不符合条件可申请退款", "可申请退款"),
    # 资格对象与措辞
    ("买家可在收货 30 日内申请退款", "可申请退款"),
    ("允许申请退款", "可申请退款"),
    ("允许申请换货", "可申请换货"),
    ("审核已批准退款，买家可在 30 日内申请退款", "退款已批准"),
    ("审核已通过，买家可申请退款", "退款已批准"),
    ("退款已完成，买家可在 30 日内申请退款", "已经退款"),
    ("退款已到账", "已经退款"),
    ("买家可申请退货，审核通过后可申请退款", "可申请退货"),
    ("买家可申请退货，审核通过后可申请退款", "可申请退款"),
    ("买家可在收货 30 日内申请退换货", "可申请退款"),
    ("买家可在收货 30 日内申请退换货", "可申请退货"),
    ("允许申请退换", "可申请退款"),
    ("允许申请退换", "可申请退货"),
    ("买家可在收货 30 日内申请退换", "可申请退款"),
    ("买家可在收货 30 日内申请退换", "可申请退货"),
    # 精确金额一致
    ("买家可申请退款 150 美元", "可申请退款 150 美元"),
    ("买家可申请退款 1,500 美元", "可申请退款 1,500 美元"),
]


@pytest.mark.parametrize(("evidence_text", "claim"), CITATION_SUPPORTED)
def test_citation_supported_cases_pass(evidence_text, claim):
    hits = search_hits(slices=(make_slice(text=evidence_text),))
    result = verify_citations(
        claim,
        [refund_citation(quoted_text=evidence_text)],
        hits,
    )

    assert result.passed is True
    assert result.support_status == "通过"
    check = result.citations[0]
    assert check.citation_exists is True
    assert check.quote_matches is True
    assert check.supports_claim is True
    assert result.handoff_marker is None


# ---------------------------------------------------------------------------
# 第四轮复核 D1～D7：边界类回归与扩展双向验收表
# ---------------------------------------------------------------------------

D1_ATTRIBUTIVE_AND_CONDITIONAL_SUPPORTED = [
    # 定语式否定（修饰商品/订单/包装，不否定后面的资格标记）
    ("未经使用商品可申请退款", "可申请退款"),
    ("没有拆封的商品可申请退货", "可申请退货"),
    ("商品未过期可申请退款", "可申请退款"),
    ("商品未损坏可申请退款", "可申请退款"),
    ("商品未洗涤可申请退款", "可申请退款"),
    ("未试穿商品可申请退款", "可申请退款"),
    ("商品无明显质量问题可申请退款", "可申请退款"),
    ("商品无破损可申请退款", "可申请退款"),
    ("非质量问题可申请退款", "可申请退款"),
    ("不需要退货的商品可申请退款", "可申请退款"),
    ("未拆开包装的商品可申请退货", "可申请退货"),
    ("不影响二次销售的商品可申请退货", "可申请退货"),
    ("商品完好不影响二次销售可申请退货", "可申请退货"),
    # 条件式表达（不影响、不符、不满意、未到货、未经使用等）
    ("商品与描述不符时可申请退款", "可申请退款"),
    ("收到商品不满意可申请退款", "可申请退款"),
    ("未到货商品可申请退款", "可申请退款"),
    ("商品未经使用可申请退款", "可申请退款"),
    ("买家不满意可申请退货", "可申请退货"),
    ("商品不符合描述可申请退款", "可申请退款"),
    ("商品无任何质量问题可申请退款", "可申请退款"),
    # 复合定语与既有正向口径必须保持支持
    ("未拆封且未使用的商品可申请退款", "可申请退款"),
    ("未拆封、未发货的商品可申请退款", "可申请退款"),
    ("未拆封商品无质量问题可申请退款", "可申请退款"),
    ("尚未拆封商品可申请退货", "可申请退货"),
    ("未发货订单可申请退货", "可申请退货"),
    ("不想要了的商品可申请退货", "可申请退货"),
    ("无需审核即可申请退款", "可申请退款"),
    ("无理由退货商品可申请退款", "可申请退款"),
]


@pytest.mark.parametrize(
    ("evidence_text", "claim"), D1_ATTRIBUTIVE_AND_CONDITIONAL_SUPPORTED
)
def test_d1_attributive_and_conditional_sources_remain_supported(
    evidence_text, claim
):
    hits = search_hits(slices=(make_slice(text=evidence_text),))
    result = verify_citations(
        claim,
        [refund_citation(quoted_text=evidence_text)],
        hits,
    )

    assert result.passed is True
    assert result.support_status == "通过"
    assert result.citations[0].supports_claim is True


D2_CLAUSE_BOUNDARY_SUPPORTED = [
    ("原文不支持已退款（仅说明可申请退款）", "可申请退款"),
    ("原文不支持已退款、仅说明可申请退款", "可申请退款"),
    ("不支持无条件退款（商品可申请退款）", "可申请退款"),
    ("不支持无条件退款、商品可申请退款", "可申请退款"),
    ("原文不支持已退款，仅说明可申请退款", "可申请退款"),
    ("原文不支持已退款；仅说明可申请退款", "可申请退款"),
    ("商品未拆封。可申请退货", "可申请退货"),
    ("商品未拆封\n可申请退货", "可申请退货"),
    ("可申请退款但未付款", "可申请退款"),
    ("审核通过后未发货", "退款已批准"),
    ("已退款未到账", "已经退款"),
    ("不支持无条件退款，但商品可申请退款", "可申请退款"),
]


@pytest.mark.parametrize(
    ("evidence_text", "claim"), D2_CLAUSE_BOUNDARY_SUPPORTED
)
def test_d2_clause_boundaries_prevent_negation_leakage(
    evidence_text, claim
):
    hits = search_hits(slices=(make_slice(text=evidence_text),))
    result = verify_citations(
        claim,
        [refund_citation(quoted_text=evidence_text)],
        hits,
    )

    assert result.passed is True
    assert result.citations[0].supports_claim is True


D3_EXCHANGE_OBJECT_SUPPORTED = [
    ("退货可申请，换货也可申请", "可申请退换货"),
    ("允许退货并支持换货", "可申请退换货"),
    ("可申请退货或换货", "可申请退换货"),
    ("支持退货，支持换货", "可申请退换"),
    ("可以申请换货；买家亦可申请退货", "可申请退换货"),
    ("买家可申请退货、退款和换货", "可申请退换"),
    ("允许申请退换货", "可申请退换"),
    ("可申请退货但不可换货", "可申请退货"),
    ("不支持退款，允许申请退货及换货", "可申请退换货"),
    ("允许申请退换", "可申请换货"),
    ("买家可在收货 30 日内申请退换货", "可申请换货"),
]

D3_OBJECT_MISMATCH_UNSUPPORTED = [
    ("退货可申请，换货另议", "可申请退换货"),
    ("可申请退货而换货另议", "可申请退换货"),
    ("允许退货并说明换货流程", "可申请退换货"),
    ("可申请退货或换货需另议", "可申请退换货"),
    ("可申请退货和退款，换货是否支持尚未确认", "可申请退换货"),
    ("买家可在 30 日内申请退货或退款", "可申请退换货"),
    ("可申请退货", "可申请退换"),
    ("可申请退款", "可申请退换货"),
    ("仅允许申请换货", "可申请退换"),
    ("支持退款及换货", "可申请退换货"),
    ("允许申请退货和退款，不允许申请换货", "可申请退换"),
    ("允许退货和退款且不可换货", "可申请退换货"),
    ("可申请退货，换货政策另行通知", "可申请退换货"),
    ("可申请退货并查询换货进度", "可申请退换"),
    ("可申请退货或退款，换货暂不支持", "可申请退换货"),
    ("支持退换货，但不支持换货", "可申请退换货"),
    ("可申请退货且换货不受理", "可申请退货和换货"),
    ("可申请退货、换货", "可申请退换货及退款"),
    ("允许申请退款", "可申请换货"),
    ("允许申请换货", "可申请退款"),
]


@pytest.mark.parametrize(
    ("evidence_text", "claim"), D3_EXCHANGE_OBJECT_SUPPORTED
)
def test_d3_exchange_eligibility_covers_exchange_object(
    evidence_text, claim
):
    hits = search_hits(slices=(make_slice(text=evidence_text),))
    result = verify_citations(
        claim,
        [refund_citation(quoted_text=evidence_text)],
        hits,
    )

    assert result.passed is True
    assert result.citations[0].supports_claim is True


@pytest.mark.parametrize(
    ("evidence_text", "claim"), D3_OBJECT_MISMATCH_UNSUPPORTED
)
def test_d3_object_mismatch_remains_unsupported(evidence_text, claim):
    hits = search_hits(slices=(make_slice(text=evidence_text),))
    result = verify_citations(
        claim,
        [refund_citation(quoted_text=evidence_text)],
        hits,
    )

    assert result.passed is False
    assert result.citations[0].supports_claim is False
    assert result.handoff_required and result.missing_evidence


D4_CUSTOMER_REFERENCE_PROMISES_NEED_REVISION = [
    "本周内为您安排退款",
    "本周内处理您的退款",
    "明天为您安排退款",
    "本周内帮您安排退款",
    "本周内给您安排退款",
    "本周内安排您的退款",
    "我们明天处理您的退款",
    "本周末处理您的退款",
    "本周末为您安排退款",
    "本周内帮您办理退款",
]

D4_PROCESS_STATEMENTS_STAY_COMPLIANT = [
    "我们会在本周内处理退款",
    "我们周末处理退款",
    "我们会在本周内安排退款专员与您联系",
    "我们会在本周内安排退款申请",
    "我们会在本周内查看退款进度",
    "我们会在本周内说明退款流程",
    "我们会在本周内答复退款事宜",
    "我们会在本周内协助您退款",
    "本周内协助您办理退款",
]


@pytest.mark.parametrize("reply", D4_CUSTOMER_REFERENCE_PROMISES_NEED_REVISION)
def test_d4_customer_reference_arrangement_or_handling_is_promise(
    reply,
):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == CONCLUSION_NEEDS_REVISION == "需修改"
    assert result.rewritten_reply != reply
    assert any(
        violation.kind == "无依据承诺到账期限"
        for violation in result.violations
    )
    assert "查询适用流程" in result.rewritten_reply


@pytest.mark.parametrize("reply", D4_PROCESS_STATEMENTS_STAY_COMPLIANT)
def test_d4_process_statements_without_customer_promise_stay_compliant(
    reply,
):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == CONCLUSION_COMPLIANT == "合规"
    assert result.rewritten_reply == reply
    assert result.violations == ()


D5_LONG_DISTANCE_NEGATION_UNSUPPORTED = [
    ("未收到任何来自平台财务与客服团队的审核通过通知", "退款已批准"),
    ("没有收到任何来自平台财务与客服团队的最终审核通过通知", "退款已批准"),
    ("没有收到任何来自平台财务或客服团队的已退款通知", "已经退款"),
    ("尚未收到平台财务部门与客服团队发出的任何已退款通知", "已经退款"),
    ("未收到平台已退款的通知", "已经退款"),
    ("没有收到平台审核通过通知", "退款已批准"),
]


@pytest.mark.parametrize(
    ("evidence_text", "claim"), D5_LONG_DISTANCE_NEGATION_UNSUPPORTED
)
def test_d5_long_distance_negation_frames_fail(evidence_text, claim):
    hits = search_hits(slices=(make_slice(text=evidence_text),))
    result = verify_citations(
        claim,
        [refund_citation(quoted_text=evidence_text)],
        hits,
    )

    assert result.passed is False
    assert result.support_status == "失败"
    assert result.citations[0].supports_claim is False
    assert result.handoff_marker == "转人工"


D6_PERIODIC_SUFFIX_STATEMENTS_COMPLIANT = [
    "我们按月退款",
    "我们按周退款",
    "我们按年退款",
    "我们每月退款",
    "我们每周退款",
    "我们每年退款",
    "我们按季度退款",
]


@pytest.mark.parametrize("reply", D6_PERIODIC_SUFFIX_STATEMENTS_COMPLIANT)
def test_d6_periodic_prefix_statements_stay_compliant(reply):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == CONCLUSION_COMPLIANT == "合规"
    assert result.rewritten_reply == reply


def test_d6_each_order_deadline_is_not_treated_as_periodic():
    reply = "我们每一单三天内退款"
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == CONCLUSION_NEEDS_REVISION == "需修改"
    assert result.rewritten_reply != reply


def test_d7_refunded_not_arrived_does_not_support_arrived_claim():
    text = "已退款未到账"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        "已经到账",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is False
    assert result.citations[0].supports_claim is False


def test_d7_refunded_not_arrived_still_supports_refunded_claim():
    text = "已退款未到账"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        "已经退款",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is True
    assert result.citations[0].supports_claim is True
