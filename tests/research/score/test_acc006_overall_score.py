"""T-207 / FR-012 五维加权总分、等级与推荐动作（ACC-006）。

先于实现编写：运行 ``python -m pytest -q tests/research/score`` 应先失败，
实现后全部通过。五维权重固定 30%、15%、25%、20%、10%；总分 >=80 A、
>=65 B、>=50 C、<50 D；A、B -> go，C -> caution，D -> abandon（Q-040）。
"""

from decimal import Decimal

from research.score import SCORE_VERSION, compute_overall_score


def test_acc006_overall_score_73_5_grade_b_go_with_breakdown_and_weights():
    result = compute_overall_score(
        keyword="宠物饮水机",
        demand=90,
        trend=70,
        competition=60,
        profit=80,
        supply_chain=50,
    )

    assert result.score_version == SCORE_VERSION == "selection_score_v1.0"
    assert result.overall_score == Decimal("73.5")
    assert result.grade == "B"
    assert result.recommendation == "go"
    assert result.complete is True
    assert result.missing_dimensions == ()
    assert result.missing_reasons == {}

    assert result.score_breakdown == {
        "demand": Decimal("90"),
        "trend": Decimal("70"),
        "competition": Decimal("60"),
        "profit": Decimal("80"),
        "supply_chain": Decimal("50"),
    }
    assert result.raw_values == result.score_breakdown
    assert result.weights == {
        "demand": Decimal("0.30"),
        "trend": Decimal("0.15"),
        "competition": Decimal("0.25"),
        "profit": Decimal("0.20"),
        "supply_chain": Decimal("0.10"),
    }
    assert result.weighted_scores == {
        "demand": Decimal("27"),
        "trend": Decimal("10.5"),
        "competition": Decimal("15"),
        "profit": Decimal("16"),
        "supply_chain": Decimal("5"),
    }
    assert sum(result.weighted_scores.values()) == Decimal("73.5")

    assert "人工决策" in result.decision_advice
    assert "不触发采购或投放" in result.decision_advice

    payload = result.to_dict()
    assert payload["score_version"] == "selection_score_v1.0"
    assert payload["keyword"] == "宠物饮水机"
    assert payload["overall_score"] == "73.5"
    assert payload["grade"] == "B"
    assert payload["recommendation"] == "go"
    assert payload["score_breakdown"]["demand"]["score"] == "90"
    assert payload["score_breakdown"]["demand"]["weight"] == "0.30"
    assert payload["score_breakdown"]["demand"]["weighted_score"] == "27"
    assert payload["weights"]["supply_chain"] == "0.10"
    assert payload["missing_dimensions"] == []
    assert payload["missing_reasons"] == {}
    assert "人工决策" in payload["decision_advice"]
