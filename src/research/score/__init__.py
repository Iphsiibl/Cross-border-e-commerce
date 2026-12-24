"""五维综合评分与推荐动作（T-207，FR-012，selection_score_v1.0）。

公开接口：
- ``compute_overall_score``：输入五维得分得到加权总分、等级、推荐动作与决策建议；
- ``score_selection``：从五维原始指标按 V1.0 离线分段表计分并汇总；
- ``score_demand`` / ``score_trend`` / ``score_competition`` /
  ``score_profit`` / ``score_supply_chain``：单维评分可独立验证。

口径：
- 权重固定：市场需求 30%、趋势 15%、竞争 25%、利润 20%、供应链 10%；
- 等级：>=80 A、>=65 B、>=50 C、<50 D；动作：A/B go、C caution、D abandon；
- 维度缺失不补零、不重排权重、不输出总分、等级与综合动作；
- 模型建议不能改分，仅作为数据单独记录；全部函数纯只读、无共享可变状态。
"""

from .dimensions import (
    score_competition,
    score_demand,
    score_profit,
    score_supply_chain,
    score_trend,
)
from .models import (
    ACTION_NOTE,
    DIMENSION_LABELS,
    DIMENSION_ORDER,
    GRADE_LABELS,
    SCORE_VERSION,
    WEIGHTS,
    CompetitorListing,
    DemandObservation,
    DimensionScore,
    Grade,
    InvalidScoreInput,
    ProfitInput,
    Recommendation,
    ScoreError,
    SelectionScoreResult,
    SupplierQuote,
    SupplyRequirement,
    SupplySearchResult,
    TrendPoint,
    TrendSeries,
)
from .overall import compute_overall_score, score_selection

__all__ = [
    "ACTION_NOTE",
    "CompetitorListing",
    "DIMENSION_LABELS",
    "DIMENSION_ORDER",
    "DemandObservation",
    "DimensionScore",
    "GRADE_LABELS",
    "Grade",
    "InvalidScoreInput",
    "ProfitInput",
    "Recommendation",
    "SCORE_VERSION",
    "ScoreError",
    "SelectionScoreResult",
    "SupplierQuote",
    "SupplyRequirement",
    "SupplySearchResult",
    "TrendPoint",
    "TrendSeries",
    "WEIGHTS",
    "compute_overall_score",
    "score_competition",
    "score_demand",
    "score_profit",
    "score_selection",
    "score_supply_chain",
    "score_trend",
]
