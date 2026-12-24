"""ACC-514：无引用或引用片段与命中原文不一致时失败，输出待补材料与转人工标记。

先于实现编写，首轮预期失败（模块尚不存在）。
"""

from service.evidence import verify_citations
from evidence_support import make_slice, refund_citation, search_hits


def test_acc514_no_citations_fails_with_missing_materials_and_handoff():
    hits = search_hits()
    result = verify_citations("可申请退款", [], hits)

    assert result.passed is False
    assert result.support_status == "失败"
    assert result.citations == ()
    assert any("缺少引用" in reason for reason in result.reasons)
    assert result.missing_evidence
    assert any("引用" in item for item in result.missing_evidence)
    assert result.handoff_marker == "转人工"
    assert result.handoff_required is True

    payload = result.to_dict()
    assert payload["support_status"] == "失败"
    assert payload["handoff_marker"] == "转人工"
    assert payload["missing_evidence"]
    assert payload["passed"] is False


def test_acc514_quote_mismatch_fails_with_missing_materials_and_handoff():
    hits = search_hits()
    result = verify_citations(
        "可申请退款",
        [refund_citation(quoted_text="买家可在收货 7 日内申请退款")],
        hits,
    )

    assert result.passed is False
    assert result.support_status == "失败"
    assert any("不一致" in reason for reason in result.reasons)
    assert result.missing_evidence
    assert result.handoff_marker == "转人工"

    check = result.citations[0]
    assert check.citation_exists is True
    assert check.quote_matches is False
    assert check.supports_claim is False
    assert check.support_status == "失败"


def test_acc514_quote_from_another_section_is_a_mismatch_for_cited_section():
    other_slice = make_slice(
        "KN-REFUND-7",
        source="S2",
        section="3.1",
        text="买家可在收货 7 日内申请退款",
    )
    hits = search_hits(slices=(make_slice(), other_slice))
    result = verify_citations(
        "可申请退款",
        [
            refund_citation(
                source="S1", section="4.2", quoted_text="买家可在收货 7 日内申请退款"
            )
        ],
        hits,
    )

    assert result.passed is False
    assert any("不一致" in reason for reason in result.reasons)
    assert result.handoff_marker == "转人工"
