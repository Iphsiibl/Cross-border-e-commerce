"""ACC-507：version 或 source 缺失的规则不可用，并说明不可核验。"""

from search_support import AS_OF, CATEGORY, REGION, make_rule
from service.search import RuleDecision, filter_rules


def test_acc507_missing_version_or_source_is_unavailable_and_unverifiable():
    rules = [
        make_rule("R-VALID"),
        make_rule("R-NO-VERSION", version=None),
        make_rule("R-NO-SOURCE", source=None),
        make_rule("R-EMPTY-VERSION", version="   "),
        make_rule("R-EMPTY-SOURCE", source=""),
        make_rule("R-NONE-BOTH", version=None, source=None),
    ]

    result = filter_rules(
        rules, as_of=AS_OF, region=REGION, platform="A", category=CATEGORY
    )

    assert [rule.rule_id for rule in result.available] == ["R-VALID"]
    excluded = {item.rule.rule_id: item for item in result.excluded}
    assert set(excluded) == {
        "R-NO-VERSION",
        "R-NO-SOURCE",
        "R-EMPTY-VERSION",
        "R-EMPTY-SOURCE",
        "R-NONE-BOTH",
    }
    assert all(
        item.decision is RuleDecision.FILTERED for item in excluded.values()
    )
    assert "不可核验" in " ".join(excluded["R-NO-VERSION"].reasons)
    assert "version" in " ".join(excluded["R-NO-VERSION"].reasons)
    assert "不可核验" in " ".join(excluded["R-NO-SOURCE"].reasons)
    assert "source" in " ".join(excluded["R-NO-SOURCE"].reasons)
    assert "version" in " ".join(excluded["R-NONE-BOTH"].reasons)
    assert "source" in " ".join(excluded["R-NONE-BOTH"].reasons)
    assert result.needs_review == ()


def test_acc507_version_and_source_required_even_when_status_published():
    rule = make_rule("R-PUBLISHED-NO-VERSION", status="published", version=None)

    result = filter_rules(
        [rule], as_of=AS_OF, region=REGION, platform="A", category=CATEGORY
    )

    assert result.available == ()
    assert result.excluded[0].decision is RuleDecision.FILTERED
    assert "不可核验" in " ".join(result.excluded[0].reasons)
