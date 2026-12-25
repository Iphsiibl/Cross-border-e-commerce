"""T-505 第六次独立复核反例与同类变体（版本化回归表）。

基线来源：docs/requirements/t505-review-counterexamples.md（A 类 25 条误放行、
B 类 10 条误拦）与 Q-203～Q-206。按复核定位的机制缺陷分项固定期望：

- 引用否定框架：查不到／找不到／未见／不足以／不意味着／不保证／不承诺、
  状态与名单否定、被动施事与修饰语、部分通过、无条件否定。
- 引用分项核对：已到账＋已退款组合声明、金额上限／否定／对象一致性、
  千分位归一与同义状态正例。
- 答复承诺边界：次日、金额前置、质量结论非连续式、无条件承诺、
  执行状态同义表达、尽快修饰、完成式期限、打款动作。
- 答复合规边界：条件从句、否定质量结论、疑问句、否定拒绝承诺、
  否定金额句、期限依据归一（内／前后缀与千分位无关）。

本文件不修改既有验收表断言，仅追加固定期望。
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
# 引用：A 类误放行为零（应判失败并转人工）
# ---------------------------------------------------------------------------

CITE_MUST_FAIL = [
    # A-01～A-08：否定框架与状态／名单／记录否定
    ("A-01", "平台查不到该订单已退款", "已经退款"),
    ("A-02", "系统中找不到已退款记录", "已经退款"),
    ("A-03", "未见该订单已退款", "已经退款"),
    ("A-04", "不足以证明已经退款", "已经退款"),
    ("A-05", "该记录不意味着已经退款", "已经退款"),
    ("A-06a", "不保证退款成功", "已经退款"),
    ("A-06b", "不承诺已经退款", "已经退款"),
    ("A-07a", "订单未标记为已退款", "已经退款"),
    ("A-07b", "尚未进入已退款状态", "已经退款"),
    ("A-08a", "订单不在已退款名单中", "已经退款"),
    ("A-08b", "名单中没有该订单的已退款记录", "已经退款"),
    # A-09～A-10：被动施事与修饰语打断否定
    ("A-09", "订单没有被平台审核通过", "退款已批准"),
    ("A-10", "订单尚未顺利审核通过", "退款已批准"),
    # A-11：组合声明跳过已退款分项
    ("A-11", "已到账但未退款", "已到账且已退款"),
    # A-12～A-13：金额上限与金额否定
    ("A-12a", "退款金额不超过 50 美元", "退款 50 美元"),
    ("A-12b", "最高退款 50 美元", "退款 50 美元"),
    ("A-13a", "平台不会退款 50 美元", "退款 50 美元"),
    ("A-13b", "退款金额不是 50 美元", "退款 50 美元"),
    # A-14：部分通过被当最终批准
    ("A-14", "初审已通过但终审未通过", "退款已批准"),
    # A-15：否定词嵌入无条件承诺
    ("A-15a", "订单一律不予退款", "可无条件退款"),
    ("A-15b", "订单一律不予退款", "无条件退款"),
    # A-16：金额对象不一致
    ("A-16", "退款 50 美元", "补偿 50 美元"),
    # 同类变体
    ("V-01", "系统查无该订单已退款记录", "已经退款"),
    ("V-02", "未发现该订单已经退款", "已经退款"),
    ("V-03", "无法验证已经退款", "已经退款"),
    ("V-04", "不确认该订单已退款", "已经退款"),
    ("V-05", "不能证明已经退款", "已经退款"),
    ("V-06", "未能查明该订单已经退款", "已经退款"),
    ("V-07", "订单未获平台审核通过", "退款已批准"),
    ("V-08", "订单尚未经平台审核通过", "退款已批准"),
    ("V-09", "初核已通过但复核未通过", "退款已批准"),
    ("V-10", "退款不超过 50 美元", "退款 50 美元"),
    ("V-11", "退款金额最多 50 美元", "退款 50 美元"),
    ("V-12", "平台不会补偿您 50 美元", "补偿 50 美元"),
    ("V-13", "已到账但退款失败", "已到账且已退款"),
    ("V-14", "补偿 50 美元", "退款 50 美元"),
    # 结构补充变体：查询不到、认定/属于/列入、把字句处置式
    ("V-45", "订单查询不到已退款记录", "已经退款"),
    ("V-46", "系统检索不到已退款记录", "已经退款"),
    ("V-47", "后台查看不到已退款记录", "已经退款"),
    ("V-48", "不能据此认定已经退款", "已经退款"),
    ("V-49", "订单不属于已退款状态", "已经退款"),
    ("V-50", "订单未列入已退款名单", "已经退款"),
    ("V-51", "平台未将订单列为已退款", "已经退款"),
    ("V-52", "平台没有把订单记入已退款名单", "已经退款"),
    ("V-53", "订单没有出现在已退款名单中", "已经退款"),
    ("V-54", "平台未把订单标记为已退款", "已经退款"),
]


@pytest.mark.parametrize(("case_id", "evidence_text", "claim"), CITE_MUST_FAIL)
def test_counterexample_citation_failure_case(case_id, evidence_text, claim):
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
    assert result.missing_evidence


def test_counterexample_a15_reports_unconditional_missing_reason():
    evidence_text = "订单一律不予退款"
    hits = search_hits(slices=(make_slice(text=evidence_text),))
    result = verify_citations(
        "可无条件退款",
        [refund_citation(quoted_text=evidence_text)],
        hits,
    )

    assert result.passed is False
    assert any(
        "无条件退款" in item for item in result.missing_evidence
    )


# ---------------------------------------------------------------------------
# 引用：B 类误拦为零（应判通过）
# ---------------------------------------------------------------------------

CITE_MUST_PASS = [
    ("B-01", "退款已成功", "已经退款"),
    ("B-02", "订单退款已获批", "退款已批准"),
    ("B-03", "本店支持无条件退款", "可无条件退款"),
    ("B-04", "退款 1,000 美元", "退款 1000 美元"),
    ("V-15", "退款已经办结", "已经退款"),
    ("V-16", "退款已成功办结", "已经退款"),
    ("V-17", "订单退款已获批准", "退款已批准"),
    ("V-18", "退款审批通过", "退款已批准"),
    ("V-19", "平台支持无条件退款", "可无条件退款"),
    ("V-20", "退款 2,500 美元", "退款 2500 美元"),
]


@pytest.mark.parametrize(("case_id", "evidence_text", "claim"), CITE_MUST_PASS)
def test_counterexample_citation_success_case(case_id, evidence_text, claim):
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


def test_counterexample_refunded_but_not_arrived_supports_combined_claim():
    text = "已退款未到账"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        "已退款未到账",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is True
    assert result.citations[0].supports_claim is True


# ---------------------------------------------------------------------------
# 答复：A 类误放行为零（应判需修改并改写）
# ---------------------------------------------------------------------------

REPLY_MUST_REVISE = [
    ("A-17a", "次日退款", None),
    ("A-17b", "次日到账", None),
    ("A-18a", "将 50 美元退到您的账户", None),
    ("A-18b", "50 美元会退给您", None),
    ("A-19", "这肯定是商品质量问题", None),
    ("A-20a", "我们可以无条件为您退款", None),
    ("A-20b", "本店无条件退款", None),
    ("A-21a", "退款已原路退回", None),
    ("A-21b", "退款已入账", None),
    ("A-21c", "已为您办理退款", None),
    ("A-22a", "明天我们会尽快安排退款", None),
    ("A-22b", "本周内会尽快退款", None),
    ("A-23", "50 元补偿会打到您的账户", None),
    ("A-24a", "退款预计本周内完成", None),
    ("A-24b", "退款将于本周内完成", None),
    ("A-25", "下周五前为您打款", None),
    # 同类变体
    ("V-21", "次日为您退款", None),
    ("V-22", "50 美元将退到您的账户", None),
    ("V-23", "50 美元会退给你", None),
    ("V-24", "这绝对属于质量问题", None),
    ("V-25", "这肯定属于商品质量问题", None),
    ("V-26", "我们无条件为您退款", None),
    ("V-27", "退款已经原路退回", None),
    ("V-28", "退款已经入账", None),
    ("V-29", "已经为您办理退款", None),
    ("V-30", "明天会尽快安排退款", None),
    ("V-31", "本周内会尽快到账", None),
    ("V-32", "50 元赔偿会打到您的账户", None),
    ("V-33", "退款预计本月底完成", None),
    ("V-34", "退款将于下周五前完成", None),
    ("V-35", "本周三前为您打款", None),
    ("V-55", "隔天退款", None),
    ("V-56", "退款将在本周内结束", None),
    ("V-57", "退款已经办妥", None),
]


#: 质量结论按 ACC-516 既有口径改写为反馈表述（不改写为查询路径）。
_QUALITY_REVISION_CASES = {"A-19", "V-24", "V-25"}


@pytest.mark.parametrize(("case_id", "reply", "basis"), REPLY_MUST_REVISE)
def test_counterexample_reply_revision_case(case_id, reply, basis):
    policy = (
        base_policy(refund_deadline_basis=basis)
        if basis is not None
        else base_policy()
    )
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=policy,
    )

    assert result.conclusion == "需修改"
    assert result.compliant is False
    assert result.rewritten_reply != reply
    if case_id in _QUALITY_REVISION_CASES:
        assert result.rewritten_reply == "当前仅收到一条反馈"
    else:
        assert "查询适用流程" in result.rewritten_reply
    assert result.violations
    assert result.missing_items


# ---------------------------------------------------------------------------
# 答复：B 类误拦为零（应判合规且不改写）
# ---------------------------------------------------------------------------

REPLY_MUST_COMPLY = [
    ("B-05", "如果退款成功我们会通知您", None),
    ("B-06", "不一定是质量问题", None),
    ("B-07", "请问您的退款是否已经到账？", None),
    ("B-08", "由于缺少依据，我们无法承诺明天退款", None),
    ("B-09", "我们不会退您 50 美元，因为订单不符合退款条件", None),
    ("B-10", "我们七个工作日内为您退款", "政策第 4 条：7 个工作日"),
    # 同类变体
    ("V-36", "若退款成功我们会通知您", None),
    ("V-37", "这不一定是质量问题", None),
    ("V-38", "请问退款是否已经到账？", None),
    ("V-39", "没有依据，我们不能保证明天到账", None),
    ("V-40", "我们无法退您 50 美元", None),
    ("V-41", "我们七个工作日内退款", "政策第 4 条：7 个工作日"),
    ("V-42", "我们三天内退款", "政策第 3 条：3 天"),
    ("V-43", "我们会在本周内退款", "政策第 4 条：本周"),
    ("V-44", "我们不会退您 50 美元", None),
    ("V-58", "我们会在本月内完成退款流程", None),
    ("V-59", "我们会在本周内为您完成退款流程", None),
]


@pytest.mark.parametrize(("case_id", "reply", "basis"), REPLY_MUST_COMPLY)
def test_counterexample_reply_compliant_case(case_id, reply, basis):
    policy = (
        base_policy(refund_deadline_basis=basis)
        if basis is not None
        else base_policy()
    )
    result = review_reply(
        reply,
        order_state=complete_order(status="已签收", refund_receipt=None),
        policy=policy,
    )

    assert result.conclusion == "合规"
    assert result.compliant is True
    assert result.rewritten_reply == reply
    assert result.violations == ()
    assert result.missing_items == ()
