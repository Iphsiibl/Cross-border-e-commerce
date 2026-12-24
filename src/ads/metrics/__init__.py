"""广告与经营指标计算（FR-057～059 / T-401）。

公开接口：
- ``compute_funnel`` 计算单个合计口径的 CTR、CPC、CVR、ACOS、ROAS（FR-057）；
- ``aggregate_facts`` 对同一分组的多行事实先汇总金额再相除，并输出错误行均值对比（FR-058）；
- ``group_facts`` 按币种、活动、归因窗口分组、阻断缺维度记录并标记归因成熟度（FR-059）。

金额与比率展示沿用 T-101 公开接口的口径；全部对象只读、不可变。
"""

from .aggregate import aggregate_facts
from .funnel import compute_funnel
from .grouping import AdScope, group_facts
from .models import (
    RECIPROCAL_NOTE,
    ROW_MEAN_WRONG_NOTE,
    SUPPORTED_WINDOWS,
    AdFact,
    AdMetricsError,
    BlockedRecord,
    FunnelMetrics,
    FunnelTotals,
    GroupResult,
    GroupedMetrics,
    InvalidMetricInput,
    MetricLine,
    NotComparableError,
    WeightedAggregate,
)

__all__ = [
    "AdFact",
    "AdMetricsError",
    "BlockedRecord",
    "FunnelMetrics",
    "FunnelTotals",
    "GroupResult",
    "GroupedMetrics",
    "InvalidMetricInput",
    "MetricLine",
    "NotComparableError",
    "RECIPROCAL_NOTE",
    "ROW_MEAN_WRONG_NOTE",
    "SUPPORTED_WINDOWS",
    "WeightedAggregate",
    "aggregate_facts",
    "compute_funnel",
    "AdScope",
    "group_facts",
]
