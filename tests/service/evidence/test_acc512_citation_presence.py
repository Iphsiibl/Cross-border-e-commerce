"""ACC-512：引用来自 hits 的 source 与 section 且原文一致时通过；
引用不存在的 source 时失败并指出引用不存在。

先于实现编写，首轮预期失败（模块尚不存在）。
"""

from service.evidence import (
    SUPPORT_FAILED,
    SUPPORT_PASSED,
    verify_citations,
)
from evidence_support import REFUND_TEXT, refund_citation, search_hits


def test_acc512_existing_hit_source_and_section_passes():
    hits = search_hits()
    assert any(hit.source == "S1" and hit.section == "4.2" for hit in hits)

    result = verify_citations(
        "可申请退款",
        [refund_citation()],
        hits,
    )

    assert result.support_status == SUPPORT_PASSED == "通过"
    assert result.passed is True
    assert result.handoff_marker is None
    assert result.handoff_required is False
    assert result.missing_evidence == ()
    assert result.claim == "可申请退款"

    check = result.citations[0]
    assert check.source == "S1"
    assert check.section == "4.2"
    assert check.quoted_text == REFUND_TEXT
    assert check.claim == "可申请退款"
    assert check.support_status == "通过"
    assert check.citation_exists is True
    assert check.quote_matches is True
    assert check.supports_claim is True
    assert check.to_dict()["support_status"] == "通过"


def test_acc512_missing_source_fails_and_points_out_citation_not_found():
    hits = search_hits()
    result = verify_citations(
        "可申请退款",
        [refund_citation(source="S9")],
        hits,
    )

    assert result.support_status == SUPPORT_FAILED == "失败"
    assert result.passed is False
    assert any("引用不存在" in reason for reason in result.reasons)
    assert any("S9" in reason for reason in result.reasons)
    assert result.handoff_marker == "转人工"
    assert result.handoff_required is True
    assert result.missing_evidence
    assert any("S9" in item for item in result.missing_evidence)

    check = result.citations[0]
    assert check.source == "S9"
    assert check.citation_exists is False
    assert check.quote_matches is False
    assert check.supports_claim is False
    assert check.support_status == "失败"
    assert any("引用不存在" in reason for reason in check.reasons)


def test_acc512_source_exists_but_section_not_in_hits_fails():
    hits = search_hits()
    result = verify_citations(
        "可申请退款",
        [refund_citation(section="9.9")],
        hits,
    )

    assert result.passed is False
    assert any("引用不存在" in reason for reason in result.reasons)
    assert any("S1" in reason and "9.9" in reason for reason in result.reasons)
    assert result.handoff_marker == "转人工"
