"""选品调研：类目穿透、竞品分析与评论分析（T-204，FR-006～FR-008）。

公开接口：
- ``build_category_tree``：类目节点与下钻深度 → 类目树（ACC-109、110）；
- ``analyze_competitors``：品类关键词或 ASIN 列表、站点 → 竞品详情、价格区间、
  平均评分与数量、预估销量估算标注（ACC-111、112）；
- ``analyze_reviews``：ASIN 或 ASIN 列表、站点、最大评论数 → 评分分布、情感分数、
  称赞点、抱怨点与改进建议；支持复用竞品分析结果的 ASIN 列表（ACC-113、114）。

已确认口径：
- 首版仅使用获准的离线样本与 US 站点（Q-016、Q-008、Q-020）；
- 类目 BSR 基准线与规模估计标注「估计值」；
- 预估销量标注「估算」与统计周期，仅周期属于 Q-137 月周期白名单时按件/月
  提供月销量；销量估算公式与质量评分权重规格未定义，按离线估算参数实现；
- 无数据、无评论、数据不可读取时返回空结构 + Low 置信度 + 说明，不编造
  （C-04、§9.7、§11.2）；模拟评论仅在显式允许兜底时使用并标注「模拟数据」；
- 所有函数只读、确定性、可并发调用；离线样本 JSON 独立存放于包内 ``data/``，
  可按路径替换以独立维护（§13.3）。Listing 质量分数权重与销量估算公式为
  离线估算参数 v1，尚未按真实类目校准。
"""

from .categories import build_category_tree
from .competitors import (
    BSR_MONTHLY_SALES_BANDS,
    BSR_OVER_LAST_MONTHLY_SALES,
    LISTING_QUALITY_MAX_SCORE,
    REVIEW_COUNT_MONTHLY_SALES_FACTOR,
    analyze_competitors,
    compute_listing_quality_score,
    normalize_asins,
)
from .models import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    DATA_SOURCE_NONE,
    DATA_SOURCE_OFFLINE,
    DATA_SOURCE_SIMULATED,
    ESTIMATE_LABEL,
    SALES_ESTIMATE_LABEL,
    SALES_UNIT_MONTHLY_PIECES,
    SIMULATED_DATA_LABEL,
    CategoryNode,
    CategoryTreeResult,
    CompetitionDataError,
    CompetitionError,
    CompetitionInputError,
    Competitor,
    CompetitorAnalysisResult,
    EstimatedSales,
    Estimate,
    KeywordPoint,
    PriceRange,
    ReviewAnalysisResult,
)
from .reviews import (
    DEFAULT_MAX_REVIEWS,
    IMPROVEMENT_SUGGESTIONS,
    PAIN_KEYWORDS,
    PRAISE_KEYWORDS,
    SENTIMENTS,
    analyze_reviews,
)

__all__ = [
    "BSR_MONTHLY_SALES_BANDS",
    "BSR_OVER_LAST_MONTHLY_SALES",
    "CONFIDENCE_HIGH",
    "CONFIDENCE_LOW",
    "CONFIDENCE_MEDIUM",
    "CategoryNode",
    "CategoryTreeResult",
    "CompetitionDataError",
    "CompetitionError",
    "CompetitionInputError",
    "Competitor",
    "CompetitorAnalysisResult",
    "DEFAULT_MAX_REVIEWS",
    "DATA_SOURCE_NONE",
    "DATA_SOURCE_OFFLINE",
    "DATA_SOURCE_SIMULATED",
    "ESTIMATE_LABEL",
    "EstimatedSales",
    "Estimate",
    "IMPROVEMENT_SUGGESTIONS",
    "KeywordPoint",
    "LISTING_QUALITY_MAX_SCORE",
    "PAIN_KEYWORDS",
    "PRAISE_KEYWORDS",
    "PriceRange",
    "REVIEW_COUNT_MONTHLY_SALES_FACTOR",
    "ReviewAnalysisResult",
    "SALES_ESTIMATE_LABEL",
    "SALES_UNIT_MONTHLY_PIECES",
    "SENTIMENTS",
    "SIMULATED_DATA_LABEL",
    "analyze_competitors",
    "analyze_reviews",
    "build_category_tree",
    "compute_listing_quality_score",
    "normalize_asins",
]
