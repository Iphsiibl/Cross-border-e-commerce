"""ACC-513：原文仅支持「可申请」时，「已批准」「到账日期」等结论核验失败并说明原因。

先于实现编写，首轮预期失败（模块尚不存在）。
"""

import pytest

from service.evidence import verify_citations
from evidence_support import make_slice, refund_citation, search_hits


def test_acc513_approved_and_arrival_claim_fails_with_specific_explanation():
    hits = search_hits()
    result = verify_citations(
        "退款已批准，明天到账",
        [refund_citation()],
        hits,
    )

    assert result.passed is False
    assert result.support_status == "失败"
    joined = "".join(result.reasons)
    assert "原文仅支持「可申请」，不支持「已批准」与「到账日期」" in joined
    assert result.handoff_marker == "转人工"

    check = result.citations[0]
    assert check.citation_exists is True
    assert check.quote_matches is True
    assert check.supports_claim is False
    assert check.support_status == "失败"
    assert any("已批准" in item for item in result.missing_evidence)
    assert any("到账日期" in item for item in result.missing_evidence)


def test_allow_apply_phrase_supports_apply_claim():
    hits = search_hits(slices=(make_slice(text="允许申请退款"),))
    result = verify_citations(
        "可申请退款",
        [refund_citation(quoted_text="允许申请退款")],
        hits,
    )

    assert result.passed is True
    assert result.support_status == "通过"


@pytest.mark.parametrize(
    ("claim", "unsupported_label"),
    [
        ("退款已批准", "已批准"),
        ("保证到账日期", "到账日期"),
        ("可无条件退款", "无条件退款"),
        ("可申请退款 50 美元", "50 美元"),
    ],
)
def test_other_overclaims_are_rejected_when_source_only_allows_application(
    claim, unsupported_label
):
    hits = search_hits(slices=(make_slice(text="允许申请退款"),))
    result = verify_citations(
        claim,
        [refund_citation(quoted_text="允许申请退款")],
        hits,
    )

    assert result.passed is False
    assert any(unsupported_label in item for item in result.missing_evidence)
    assert result.handoff_marker == "转人工"

# ---------------------------------------------------------------------------
# M2 / L1：FR-081 支持性判定边界（返工）
# ---------------------------------------------------------------------------


def test_m2_return_eligibility_does_not_support_refund_claim():
    text = "买家可在收货 7 日内申请退货"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        "可申请退款",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is False
    check = result.citations[0]
    assert check.citation_exists is True
    assert check.quote_matches is True
    assert check.supports_claim is False
    joined = "".join(result.reasons)
    assert "退货" in joined
    assert "退款" in joined
    assert result.handoff_marker == "转人工"


def test_m2_refund_eligibility_does_not_support_return_claim():
    text = "买家可在收货 7 日内申请退款"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        "可申请退货",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is False
    assert result.citations[0].supports_claim is False
    assert any("退货" in item for item in result.missing_evidence)
    assert result.handoff_marker == "转人工"


def test_m2_negated_approval_in_source_does_not_support_approved_claim():
    text = "原文仅支持可申请，不支持已批准"
    hits = search_hits(slices=(make_slice(text=text),), query="申请")
    result = verify_citations(
        "退款已批准",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is False
    assert result.citations[0].supports_claim is False
    joined = "".join(result.reasons)
    assert "已批准" in joined
    assert result.handoff_marker == "转人工"


def test_m2_negated_unconditional_in_source_does_not_support_unconditional_claim():
    text = "可申请退款，但不支持无条件退款"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        "可无条件退款",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is False
    assert result.citations[0].supports_claim is False
    assert any(
        "无条件退款" in item for item in result.missing_evidence
    )


def test_m2_negated_refunded_in_source_does_not_support_already_refunded_claim():
    text = "原文未确认已退款，仅说明可申请退款"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        "已经退款",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is False
    assert result.citations[0].supports_claim is False
    assert any("已退款" in item for item in result.missing_evidence)


def test_m2_positive_approval_marker_still_supports_approved_claim():
    text = "审核已批准退款，买家可在 30 日内申请退款"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        "退款已批准",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is True
    assert result.citations[0].supports_claim is True


def test_m2_positive_refunded_marker_still_supports_already_refunded_claim():
    text = "退款已完成，买家可在 30 日内申请退款"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        "已经退款",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is True
    assert result.citations[0].supports_claim is True


@pytest.mark.parametrize("amount_label", ["50 块", "50 欧元"])
def test_l1_citation_amount_units_are_checked(amount_label):
    text = "允许申请退款"
    hits = search_hits(slices=(make_slice(text=text),))
    result = verify_citations(
        f"可申请退款 {amount_label}",
        [refund_citation(quoted_text=text)],
        hits,
    )

    assert result.passed is False
    assert any(amount_label in item for item in result.missing_evidence)
