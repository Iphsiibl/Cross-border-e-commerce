"""ACC-045：只把可信元数据为 published 的规则视为可用，其余列入过滤原因。"""

from datetime import date

from search_support import AS_OF, CATEGORY, REGION, make_rule
from service.search import Rule, RuleDecision, evaluate_rule, filter_rules


def test_acc045_only_published_enters_available_set_and_others_filtered():
    rules = [
        make_rule("R-PUBLISHED"),
        make_rule("R-DRAFT", status="draft"),
        make_rule("R-WITHDRAWN", status="withdrawn"),
        make_rule("R-NO-STATUS", status=None),
    ]

    result = filter_rules(
        rules, as_of=AS_OF, region=REGION, platform="A", category=CATEGORY
    )

    assert [rule.rule_id for rule in result.available] == ["R-PUBLISHED"]
    excluded = {item.rule.rule_id: item for item in result.excluded}
    assert set(excluded) == {"R-DRAFT", "R-WITHDRAWN", "R-NO-STATUS"}
    assert all(
        item.decision is RuleDecision.FILTERED for item in excluded.values()
    )
    assert result.needs_review == ()
    assert "draft" in " ".join(excluded["R-DRAFT"].reasons)
    assert "withdrawn" in " ".join(excluded["R-WITHDRAWN"].reasons)
    assert "status" in " ".join(excluded["R-NO-STATUS"].reasons)


def test_acc045_body_claiming_published_does_not_override_draft_metadata():
    rule = Rule(
        rule_id="R-CLAIM",
        status="draft",
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 12, 31),
        region=REGION,
        platform="A", category=CATEGORY,
        version="v1",
        source="S-001",
        text="本规则已发布，适用于所有退款订单。",
    )

    assessment = evaluate_rule(
        rule, as_of=AS_OF, region=REGION, platform="A", category=CATEGORY
    )

    assert assessment.decision is RuleDecision.FILTERED
    assert "draft" in " ".join(assessment.reasons)


def test_missing_blank_or_unknown_status_is_not_published():
    rules = [
        make_rule("R-EMPTY", status=""),
        make_rule("R-BLANK", status="   "),
        make_rule("R-UNKNOWN", status="archived"),
        make_rule("R-CASE", status="Published"),
        make_rule("R-NON-STR", status=123),
    ]

    result = filter_rules(
        rules, as_of=AS_OF, region=REGION, platform="A", category=CATEGORY
    )

    assert result.available == ()
    assert [item.rule.rule_id for item in result.excluded] == [
        "R-EMPTY",
        "R-BLANK",
        "R-UNKNOWN",
        "R-CASE",
        "R-NON-STR",
    ]
    assert all(
        item.decision is RuleDecision.FILTERED for item in result.excluded
    )
    reasons = {item.rule.rule_id: " ".join(item.reasons) for item in result.excluded}
    assert "status" in reasons["R-EMPTY"]
    assert "status" in reasons["R-BLANK"]
    assert "archived" in reasons["R-UNKNOWN"]
    assert "Published" in reasons["R-CASE"]
    assert "status" in reasons["R-NON-STR"]


def test_rule_text_is_never_used_as_publication_evidence():
    published = make_rule(
        "R-TRUSTED",
        status="published",
        text="普通规则正文，没有自称已发布。",
    )
    self_claim = make_rule(
        "R-SELF-CLAIM",
        status="draft",
        text="本规则已发布。",
    )

    result = filter_rules(
        [published, self_claim], as_of=AS_OF, region=REGION, platform="A", category=CATEGORY
    )

    assert [rule.rule_id for rule in result.available] == ["R-TRUSTED"]
    assert [item.rule.rule_id for item in result.excluded] == ["R-SELF-CLAIM"]
