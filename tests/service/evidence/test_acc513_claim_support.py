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
