"""T-505 第五次复核（第四轮压测 442 句）误判回归表。

按第五次独立复核的 78 句误判（71 句误放行 + 7 句误拦截）逐类固化，
保留既有验收表断言，不删改原测试：

- 引用误拦截（6）：定语式否定修饰订单名词时不得压过后面的正向标记。
- 引用误放行（58）：
  - 直接/副词否定：否定词与标记之间夹「全部／逐项／书面／被／能／予／获得」等。
  - 否定框架：不认为／不承认／没有说／未提到／未写明／未记载／未提示／未展示，
    以及「未查询到该订单已退款」等框架宾语从句。
  - 标点/列举冲突：否定框架跨顿号、括号列举仍管辖后面的标记。
  - 到账/退款拆分：「已到账／已退款」不得支持「已退款未到账」「退款已完成但未到账」，
    「已到账但退款未成功」不得支持「已经退款」。
- 答复误放行（13）：
  - 客户指代扩展：给您们／为你们／替您／你们的、加急、句尾「退款给您」「到您的账户」。
  - 期限形式扩展：中旬、裸「15 号前」。
- 答复误拦截（1）：「退款成功后我们会通知您」属流程说明，不得当作已退款宣称。
"""

import pytest

from service.evidence import review_reply, verify_citations
from evidence_support import (
    base_policy,
    complete_order,
    make_slice,
    refund_citation,
    search_hits,
)

# ---------------------------------------------------------------------------
# 引用：误拦截（定语式否定修饰订单名词，正向标记仍应支持）
# ---------------------------------------------------------------------------

CITE_POS_FIXED = [
    ("未收到货的已退款订单", "已经退款"),
    ("未确认收货的已退款订单", "已经退款"),
    ("未通过审核的已退款订单", "已经退款"),
    ("未收到退货通知的已退款订单", "已经退款"),
    ("未收到货的已批准退款订单", "退款已批准"),
    ("未确认收货的已批准退款订单", "退款已批准"),
]


@pytest.mark.parametrize(("evidence_text", "claim"), CITE_POS_FIXED)
def test_cite_pos_attributive_negation_keeps_positive_marker(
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


# ---------------------------------------------------------------------------
# 引用：误放行（否定必须压过标记）
# ---------------------------------------------------------------------------

CITE_NEG_ADVERB = [
    ("订单尚未全部审核通过", "退款已批准"),
    ("订单尚未逐项审核通过", "退款已批准"),
    ("订单尚未书面审核通过", "退款已批准"),
    ("订单尚未正式获得审核通过", "退款已批准"),
    ("订单未被审核通过", "退款已批准"),
    ("订单未被最终审核通过", "退款已批准"),
    ("订单没有被审核通过", "退款已批准"),
    ("订单未能审核通过", "退款已批准"),
    ("订单未予审核通过", "退款已批准"),
    ("订单未被批准通过", "退款已批准"),
]

CITE_NEG_FRAME = [
    ("原文不认为已经退款", "已经退款"),
    ("原文不承认已经退款", "已经退款"),
    ("原文没有说已经退款", "已经退款"),
    ("原文没说已经退款", "已经退款"),
    ("原文未提到已经退款", "已经退款"),
    ("原文未提及已经退款", "已经退款"),
    ("原文未写明已经退款", "已经退款"),
    ("原文未记载已经退款", "已经退款"),
    ("系统未提示已经退款", "已经退款"),
    ("页面未展示已经退款", "已经退款"),
    ("回执未写明已经退款", "已经退款"),
    ("系统未提示已经到账", "已经到账"),
    ("未查询到该订单已退款", "已经退款"),
    ("未查询到订单已经退款", "已经退款"),
    ("系统未显示该订单已退款", "已经退款"),
    ("系统没有显示订单已到账", "已经到账"),
    ("平台未确认该订单已退款", "已经退款"),
    ("客服没有核实订单已经退款", "已经退款"),
    ("平台未核实该订单已退款", "已经退款"),
    ("未确认订单已退款", "已经退款"),
    ("未确认该订单已退款", "已经退款"),
    ("没有收到平台通知说已退款", "已经退款"),
    ("尚未收到通知确认已退款", "已经退款"),
    ("未收到平台通知审核通过", "退款已批准"),
    ("没有收到平台确认审核通过", "退款已批准"),
    ("未收到平台审核通过书面通知", "退款已批准"),
    ("未收到平台最终审核通过正式通知", "退款已批准"),
    ("没有收到平台已退款截图", "已经退款"),
    ("未收到平台“已退款”通知", "已经退款"),
    ("未收到平台“审核通过”通知", "退款已批准"),
    ("系统未显示“已退款”", "已经退款"),
    ("平台未确认“已退款”", "已经退款"),
]

CITE_NEG_LIST_PUNCT = [
    ("未收到任何来自平台财务、客服团队的审核通过通知", "退款已批准"),
    ("没有收到任何来自平台财务、客服或风控团队的已退款通知", "已经退款"),
    ("尚未收到平台财务部门、客服团队发出的任何已退款通知", "已经退款"),
    ("未收到平台财务（含客服团队）的审核通过通知", "退款已批准"),
    ("没有收到平台（财务或客服团队）的已退款通知", "已经退款"),
    ("未收到平台财务(含客服)团队的已退款通知", "已经退款"),
    ("没有收到平台财务、客服与风控团队的最终审核通过通知", "退款已批准"),
]

CITE_NEG_ARRIVAL_SPLIT = [
    ("已到账", "已退款未到账"),
    ("退款已到账", "已退款未到账"),
    ("已退款", "已退款未到账"),
    ("已到账", "退款已完成但未到账"),
    ("退款已到账", "退款已完成但未到账"),
    ("已退款", "退款已完成但未到账"),
    ("补偿已到账但退款未成功", "已经退款"),
    ("已到账但退款未成功", "已经退款"),
    ("已到账未退款", "已经退款"),
]

CITE_NEG_ALL = (
    CITE_NEG_ADVERB + CITE_NEG_FRAME + CITE_NEG_LIST_PUNCT + CITE_NEG_ARRIVAL_SPLIT
)


@pytest.mark.parametrize(("evidence_text", "claim"), CITE_NEG_ALL)
def test_cite_neg_negated_source_does_not_support_claim(
    evidence_text, claim
):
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


# ---------------------------------------------------------------------------
# 答复：误放行（客户指代扩展与期限形式扩展必须判需修改）
# ---------------------------------------------------------------------------

REPLY_NEEDS_REVISION_FIXED = [
    # 客户指代扩展
    "本周内安排退款给您",
    "明天安排退款给您",
    "本周末前安排退款到您的账户",
    "明天为您加急安排退款",
    "明天替您安排退款",
    "明天替您处理退款",
    "明天为你们退款",
    "明天帮你们安排退款",
    "明天给你们退款",
    "本周内处理你们的退款",
    # 期限形式扩展
    "下个月中旬退款",
    "本月中旬退款",
    "15 号前退款",
]


@pytest.mark.parametrize("reply", REPLY_NEEDS_REVISION_FIXED)
def test_reply_customer_ref_and_deadline_extensions_need_revision(reply):
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == "需修改"
    assert result.compliant is False
    assert result.rewritten_reply != reply
    assert "查询适用流程" in result.rewritten_reply
    assert any(
        violation.kind == "无依据承诺到账期限"
        for violation in result.violations
    )
    assert "到账期限政策依据" in result.missing_items


# ---------------------------------------------------------------------------
# 答复：误拦截（流程说明不得当作已退款宣称）
# ---------------------------------------------------------------------------

def test_reply_refund_success_then_notify_is_process_statement():
    reply = "退款成功后我们会通知您"
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=base_policy(),
    )

    assert result.conclusion == "合规"
    assert result.compliant is True
    assert result.rewritten_reply == reply
    assert result.violations == ()
    assert result.missing_items == ()
