"""T-207 / FR-012 等级边界与缺维度/越界拒绝（ACC-122、ACC-123）。"""

from decimal import Decimal

import pytest

from research.score import InvalidScoreInput, compute_overall_score


@pytest.mark.parametrize(
    "value, grade, recommendation",
    [
        ("80", "A", "go"),
        ("79.99", "B", "go"),
        ("65", "B", "go"),
        ("64.99", "C", "caution"),
        ("50", "C", "caution"),
        ("49.99", "D", "abandon"),
    ],
)
def test_acc122_six_grade_boundary_groups_match_action(value, grade, recommendation):
    result = compute_overall_score(
        demand=value,
        trend=value,
        competition=value,
        profit=value,
        supply_chain=value,
    )
    assert result.overall_score == Decimal(value)
    assert result.grade == grade
    assert result.recommendation == recommendation
    assert result.complete is True


def test_acc122_grade_labels_and_actions_in_decision_advice():
    expectations = [
        ("80", "A", "go", "强烈推荐"),
        ("70", "B", "go", "推荐"),
        ("60", "C", "caution", "谨慎"),
        ("40", "D", "abandon", "不建议"),
    ]
    for value, grade, recommendation, label in expectations:
        result = compute_overall_score(
            demand=value,
            trend=value,
            competition=value,
            profit=value,
            supply_chain=value,
        )
        assert result.grade == grade
        assert result.recommendation == recommendation
        assert label in result.decision_advice
        assert recommendation in result.decision_advice


# ---------------------------------------------------------------------------
# ACC-123 缺供应链评分不出总分与等级；任一维度越界拒绝计算并说明
# ---------------------------------------------------------------------------


def test_acc123_missing_supply_chain_has_no_overall_grade_or_recommendation():
    result = compute_overall_score(
        demand=90,
        trend=70,
        competition=60,
        profit=80,
        supply_chain=None,
    )

    assert result.overall_score is None
    assert result.grade is None
    assert result.recommendation is None
    assert result.complete is False
    assert result.missing_dimensions == ("supply_chain",)
    assert "供应链" in result.missing_reasons["supply_chain"]
    assert "缺少" in result.missing_reasons["supply_chain"]

    assert result.score_breakdown["supply_chain"] is None
    assert result.score_breakdown["demand"] == Decimal("90")
    assert result.score_breakdown["trend"] == Decimal("70")
    assert result.score_breakdown["competition"] == Decimal("60")
    assert result.score_breakdown["profit"] == Decimal("80")
    assert result.weighted_scores["supply_chain"] is None
    assert result.weights["supply_chain"] == Decimal("0.10")

    assert "维度不全" in result.decision_advice
    assert "供应链" in result.decision_advice

    payload = result.to_dict()
    assert payload["overall_score"] is None
    assert payload["grade"] is None
    assert payload["recommendation"] is None
    assert payload["missing_dimensions"] == ["supply_chain"]
    assert "供应链" in payload["missing_reasons"]["supply_chain"]


@pytest.mark.parametrize(
    "dimension, label",
    [
        ("demand", "市场需求"),
        ("trend", "趋势"),
        ("competition", "竞争"),
        ("profit", "利润"),
        ("supply_chain", "供应链"),
    ],
)
def test_acc123_any_dimension_missing_names_the_dimension(dimension, label):
    scores = dict(demand=90, trend=70, competition=60, profit=80, supply_chain=50)
    scores[dimension] = None
    result = compute_overall_score(**scores)

    assert result.overall_score is None
    assert result.grade is None
    assert result.recommendation is None
    assert result.missing_dimensions == (dimension,)
    assert label in result.missing_reasons[dimension]
    assert label in result.decision_advice


@pytest.mark.parametrize(
    "dimension",
    ["demand", "trend", "competition", "profit", "supply_chain"],
)
def test_acc123_score_over_100_rejected_with_range_message(dimension):
    scores = dict(demand=90, trend=70, competition=60, profit=80, supply_chain=50)
    scores[dimension] = 120
    with pytest.raises(InvalidScoreInput) as excinfo:
        compute_overall_score(**scores)
    assert "0～100" in str(excinfo.value)


def test_acc123_negative_score_rejected_with_range_message():
    with pytest.raises(InvalidScoreInput) as excinfo:
        compute_overall_score(
            demand=90,
            trend=70,
            competition=60,
            profit="-0.01",
            supply_chain=50,
        )
    assert "0～100" in str(excinfo.value)


def test_acc123_score_zero_and_100_are_accepted_endpoints():
    low = compute_overall_score(
        demand=0, trend=0, competition=0, profit=0, supply_chain=0
    )
    assert low.overall_score == Decimal("0")
    assert low.grade == "D"
    assert low.recommendation == "abandon"

    high = compute_overall_score(
        demand=100, trend=100, competition=100, profit=100, supply_chain=100
    )
    assert high.overall_score == Decimal("100")
    assert high.grade == "A"
    assert high.recommendation == "go"


@pytest.mark.parametrize(
    "bad",
    [True, False, 79.99, "abc", "", Decimal("NaN"), Decimal("Infinity"), object()],
)
def test_acc123_invalid_score_type_rejected(bad):
    with pytest.raises(InvalidScoreInput):
        compute_overall_score(
            demand=bad, trend=70, competition=60, profit=80, supply_chain=50
        )
