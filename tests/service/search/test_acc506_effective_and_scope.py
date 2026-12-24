"""ACC-506：占位或缺失有效期标 needs_review；EU 规则用于 US 时被过滤。"""

from datetime import date, datetime

from search_support import AS_OF, CATEGORY, REGION, make_rule
from service.search import RuleDecision, evaluate_rule, filter_rules


def test_acc506_sentinel_or_missing_effective_to_marks_needs_review():
    sentinel = make_rule(
        "R-9999", effective_to="9999-12-31"
    )
    missing_to = make_rule("R-MISSING-TO", effective_to=None)
    missing_from = make_rule("R-MISSING-FROM", effective_from=None)
    valid = make_rule("R-VALID")

    result = filter_rules(
        [sentinel, missing_to, missing_from, valid],
        as_of=AS_OF,
        region=REGION,
        platform="A", category=CATEGORY,
    )

    assert [rule.rule_id for rule in result.available] == ["R-VALID"]
    excluded = {item.rule.rule_id: item for item in result.excluded}
    assert set(excluded) == {"R-9999", "R-MISSING-TO", "R-MISSING-FROM"}
    assert all(
        item.decision is RuleDecision.NEEDS_REVIEW
        for item in excluded.values()
    )
    assert "9999-12-31" in " ".join(excluded["R-9999"].reasons)
    assert "needs_review" in " ".join(excluded["R-9999"].reasons)
    assert "effective_to" in " ".join(excluded["R-MISSING-TO"].reasons)
    assert "needs_review" in " ".join(excluded["R-MISSING-TO"].reasons)
    assert "effective_from" in " ".join(excluded["R-MISSING-FROM"].reasons)
    assert [item.rule.rule_id for item in result.needs_review] == [
        "R-9999",
        "R-MISSING-TO",
        "R-MISSING-FROM",
    ]


def test_acc506_eu_rule_for_us_scope_is_filtered_with_reason():
    eu_rule = make_rule("R-EU", region="EU")
    us_rule = make_rule("R-US", region="US")

    result = filter_rules(
        [eu_rule, us_rule], as_of=AS_OF, region="US", platform="A", category=CATEGORY
    )

    assert [rule.rule_id for rule in result.available] == ["R-US"]
    excluded = {item.rule.rule_id: item for item in result.excluded}
    assert set(excluded) == {"R-EU"}
    assert excluded["R-EU"].decision is RuleDecision.FILTERED
    reason = " ".join(excluded["R-EU"].reasons)
    assert "EU" in reason and "US" in reason
    assert "地区" in reason


def test_category_mismatch_is_filtered_with_reason():
    rule = make_rule("R-CHARGER", category="充电器")

    result = filter_rules(
        [rule], as_of=AS_OF, region=REGION, platform="A", category="服装"
    )

    assert result.available == ()
    assert result.excluded[0].decision is RuleDecision.FILTERED
    reason = " ".join(result.excluded[0].reasons)
    assert "充电器" in reason and "服装" in reason
    assert "类目" in reason


def test_missing_region_or_category_is_filtered_not_treated_as_global():
    rules = [
        make_rule("R-NO-REGION", region=None),
        make_rule("R-NO-CATEGORY", category=""),
    ]

    result = filter_rules(
        rules, as_of=AS_OF, region=REGION, platform="A", category=CATEGORY
    )

    assert result.available == ()
    assert [item.rule.rule_id for item in result.excluded] == [
        "R-NO-REGION",
        "R-NO-CATEGORY",
    ]
    assert all(
        item.decision is RuleDecision.FILTERED for item in result.excluded
    )
    reasons = {item.rule.rule_id: " ".join(item.reasons) for item in result.excluded}
    assert "region" in reasons["R-NO-REGION"]
    assert "category" in reasons["R-NO-CATEGORY"]


def test_effective_date_boundaries_are_inclusive_and_expired_or_future_filtered():
    at_start = make_rule(
        "R-START", effective_from=date(2026, 9, 20), effective_to=date(2026, 10, 1)
    )
    at_end = make_rule(
        "R-END", effective_from=date(2026, 1, 1), effective_to=date(2026, 9, 20)
    )
    future = make_rule(
        "R-FUTURE", effective_from=date(2026, 9, 21), effective_to=date(2026, 12, 31)
    )
    expired = make_rule(
        "R-EXPIRED", effective_from=date(2026, 1, 1), effective_to=date(2026, 9, 19)
    )

    result = filter_rules(
        [at_start, at_end, future, expired],
        as_of=date(2026, 9, 20),
        region=REGION,
        platform="A", category=CATEGORY,
    )

    assert [rule.rule_id for rule in result.available] == ["R-START", "R-END"]
    excluded = {item.rule.rule_id: item for item in result.excluded}
    assert set(excluded) == {"R-FUTURE", "R-EXPIRED"}
    assert all(
        item.decision is RuleDecision.FILTERED for item in excluded.values()
    )
    assert "生效" in " ".join(excluded["R-FUTURE"].reasons)
    assert "过期" in " ".join(excluded["R-EXPIRED"].reasons)


def test_dates_that_cannot_be_strictly_expressed_mark_needs_review():
    bad_cases = [
        make_rule("R-BAD-FORMAT", effective_from="2026/01/01"),
        make_rule("R-INVALID", effective_to="2026-02-30"),
        make_rule("R-DATETIME", effective_from=datetime(2026, 1, 1, 8, 0)),
        make_rule(
            "R-REVERSED",
            effective_from=date(2026, 10, 1),
            effective_to=date(2026, 9, 1),
        ),
        make_rule("R-YEAR-9999", effective_from=date(9999, 1, 1)),
    ]

    result = filter_rules(
        bad_cases, as_of=AS_OF, region=REGION, platform="A", category=CATEGORY
    )

    assert result.available == ()
    assert all(
        item.decision is RuleDecision.NEEDS_REVIEW
        for item in result.excluded
    )
    assert all(
        "needs_review" in " ".join(item.reasons)
        for item in result.excluded
    )


def test_iso_date_strings_are_accepted_and_normalized_as_dates():
    rule = make_rule(
        "R-ISO", effective_from="2026-01-01", effective_to="2026-12-31"
    )

    assessment = evaluate_rule(
        rule, as_of=AS_OF, region=REGION, platform="A", category=CATEGORY
    )

    assert assessment.decision is RuleDecision.AVAILABLE
    assert assessment.reasons == ()


def test_review_platform_comes_from_trusted_metadata_and_context():
    from search_support import STUDENT_KEY, make_service, make_slice

    slices = [
        make_slice("ok", platform="A", text="paid_cents"),
        make_slice("other", platform="B", text="paid_cents"),
        make_slice("unknown", platform=None, text="paid_cents"),
    ]
    service = make_service(slices, platform="A")
    result = service.search("paid_cents", api_key=STUDENT_KEY)
    assert [hit.id for hit in result.hits] == ["ok"]
    assert result.validation.filtered_count == 2
