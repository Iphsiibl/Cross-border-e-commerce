"""选品调研市场概览与趋势分析（T-203 / FR-004、FR-005）。

公开接口：
- ``analyze_market_overview``：输入关键词、站点与获批离线样本，复算商品
  总数、价格/评分/评论数统计、品牌数量、品牌集中度、Top 品牌、新品数量
  与占比、数据来源、置信度与数据更新时间；
- ``analyze_trend``：输入关键词、站点、时间范围与 Google Trends 离线样本
  （``TrendSeries``），复算趋势方向、增长率、同比增速、峰值月份与序列。

口径：
- 首版仅使用获准的离线样本，不在线抓取（Q-016）；
- 数据源不可用或样本为空/序列不足时返回字段齐全的空结构或 stable + Low
  置信度与原因说明，不编造、不补 0，也不误判为趋势下行（ACC-020、ACC-108）；
- 品牌集中度复用 FR-012 的 CR3 清洗与计算；具名商品不足 20 件时只影响
  该指标并说明原因（ACC-003）；
- 趋势方向阈值严格按 >1.1 为 up、<0.9 为 down，边界值 1.1 与 0.9 为
  stable（ACC-107）；
- 全部函数纯只读、对象不可变，可安全并发调用。

离线统计口径（Q-154～165）：
- 价格标准差按总体标准差（除以 N）计算；
- 新品采用样本显式布尔标记 ``is_new``，缺失按非新品处理并记录说明；
- 评分/评论数分布以数量、均值、最值、中位数等统计量呈现，不自行分桶；
- 置信度：断源/空样本/趋势不可用为 Low；样本可用但有缺失项或品牌集中度
  不可算、或最近不足连续 24 个月为 Medium；完整有效为 High。
"""

from .market import analyze_market_overview
from .models import (
    BrandShare,
    Confidence,
    InvalidMarketInput,
    MARKET_DATA_SOURCE,
    MarketError,
    MarketOverviewResult,
    MarketSample,
    MarketSampleItem,
    PeakMonth,
    PriceStats,
    RatingStats,
    ReviewStats,
    TREND_DATA_SOURCE,
    TrendAnalysisResult,
    TrendDirection,
)
from .trend import analyze_trend

__all__ = [
    "BrandShare",
    "Confidence",
    "InvalidMarketInput",
    "MARKET_DATA_SOURCE",
    "MarketError",
    "MarketOverviewResult",
    "MarketSample",
    "MarketSampleItem",
    "PeakMonth",
    "PriceStats",
    "RatingStats",
    "ReviewStats",
    "TREND_DATA_SOURCE",
    "TrendAnalysisResult",
    "TrendDirection",
    "analyze_market_overview",
    "analyze_trend",
]
