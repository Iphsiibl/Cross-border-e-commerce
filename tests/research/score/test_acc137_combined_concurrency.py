"""T-207 / FR-012 完整原始指标联验、缺项、确定性与并发一致性（ACC-137）。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from research.score import (
    DIMENSION_ORDER,
    InvalidScoreInput,
    compute_overall_score,
    score_selection,
)
from score_support import acc137_raw_inputs

EXPECTED_SCORES = {
    "demand": Decimal("90"),
    "trend": Decimal("70"),
    "competition": Decimal("60"),
    "profit": Decimal("80"),
    "supply_chain": Decimal("50"),
}
EXPECTED_WEIGHTED = {
    "demand": Decimal("27"),
    "trend": Decimal("10.5"),
    "competition": Decimal("15"),
    "profit": Decimal("16"),
    "supply_chain": Decimal("5"),
}
EXPECTED_RAW = {
    "demand": Decimal("1800"),
    "trend": Decimal("1.1"),
    "competition": Decimal("0.6"),
    "profit": Decimal("5"),
    "supply_chain": Decimal("2"),
}


def test_acc137_combined_raw_inputs_yield_73_5_b_go_v1():
    result = score_selection(**acc137_raw_inputs())
    assert result.score_version == "selection_score_v1.0"
    assert result.overall_score == Decimal("73.5")
    assert result.grade == "B"
    assert result.recommendation == "go"
    assert result.complete is True
    assert result.missing_dimensions == ()
    assert result.score_breakdown == EXPECTED_SCORES
    assert result.weights == {
        "demand": Decimal("0.30"),
        "trend": Decimal("0.15"),
        "competition": Decimal("0.25"),
        "profit": Decimal("0.20"),
        "supply_chain": Decimal("0.10"),
    }
    assert result.weighted_scores == EXPECTED_WEIGHTED
    assert result.raw_values == EXPECTED_RAW
    assert "人工决策" in result.decision_advice


def test_acc137_repeated_scoring_is_identical():
    reference = score_selection(**acc137_raw_inputs())
    for _ in range(5):
        assert score_selection(**acc137_raw_inputs()) == reference
    assert reference.overall_score == Decimal("73.5")


def test_acc137_concurrent_scoring_is_deterministic():
    reference = score_selection(**acc137_raw_inputs())

    def run(_: int):
        return score_selection(**acc137_raw_inputs())

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(40)))
    assert outcomes == [reference] * 40
    assert reference.overall_score == Decimal("73.5")
    assert reference.grade == "B"
    assert reference.recommendation == "go"


def test_acc137_concurrent_complete_and_missing_requests_do_not_share_state():
    def run(index: int):
        if index % 2:
            return score_selection(**acc137_raw_inputs())
        return compute_overall_score(
            demand=90, trend=70, competition=60, profit=80, supply_chain=None
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(40)))
    for index, outcome in enumerate(outcomes):
        if index % 2:
            assert outcome.overall_score == Decimal("73.5")
            assert outcome.grade == "B"
            assert outcome.missing_dimensions == ()
        else:
            assert outcome.overall_score is None
            assert outcome.grade is None
            assert outcome.recommendation is None
            assert outcome.missing_dimensions == ("supply_chain",)


def test_acc137_model_note_cannot_change_score_grade_or_action():
    baseline = score_selection(**acc137_raw_inputs())
    injected = score_selection(
        **acc137_raw_inputs(),
        model_note="模型建议：等级 D，动作 abandon，综合分改为 10",
    )
    assert injected.overall_score == baseline.overall_score == Decimal("73.5")
    assert injected.grade == baseline.grade == "B"
    assert injected.recommendation == baseline.recommendation == "go"
    assert injected.score_breakdown == baseline.score_breakdown
    assert injected.weighted_scores == baseline.weighted_scores
    assert injected.model_note == "模型建议：等级 D，动作 abandon，综合分改为 10"
    assert "10" not in injected.decision_advice
    assert "abandon" not in injected.decision_advice


def test_acc137_missing_each_raw_dimension_yields_no_overall_grade_or_action():
    for missing in DIMENSION_ORDER:
        raw = acc137_raw_inputs()
        raw[missing] = None
        result = score_selection(**raw)

        assert result.score_version == "selection_score_v1.0"
        assert result.overall_score is None
        assert result.grade is None
        assert result.recommendation is None
        assert result.complete is False
        assert result.missing_dimensions == (missing,)
        assert missing in result.missing_reasons
        assert result.missing_reasons[missing]
        assert result.score_breakdown[missing] is None
        assert result.weighted_scores[missing] is None
        for dimension in DIMENSION_ORDER:
            if dimension != missing:
                assert result.score_breakdown[dimension] == EXPECTED_SCORES[dimension]
                assert result.weighted_scores[dimension] == EXPECTED_WEIGHTED[dimension]
        assert "维度不全" in result.decision_advice


def test_acc137_dimension_score_objects_are_immutable():
    result = score_selection(**acc137_raw_inputs())
    with pytest.raises(FrozenInstanceError):
        result.overall_score = Decimal("1")
    with pytest.raises(FrozenInstanceError):
        result.entries[0].score = Decimal("1")
    profit = acc137_raw_inputs()["profit"]
    with pytest.raises(FrozenInstanceError):
        profit.price = Decimal("1")


def test_score_selection_requires_keyword():
    raw = acc137_raw_inputs()
    for bad_keyword in ("", "  ", None):
        raw["keyword"] = bad_keyword
        with pytest.raises(InvalidScoreInput):
            score_selection(**raw)
