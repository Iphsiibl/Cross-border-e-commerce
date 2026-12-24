"""finance.bridge —— 单笔利润桥与历史汇率复算（FR-043 / FR-044 / T-103）。

- 利润桥：净销售 = 标价销售 − 折扣 − 退款；
  贡献利润 = 净销售 − 商品成本 − 平台费 − 履约费 − 广告费；
  贡献率 = 贡献利润 ÷ 净销售；净销售不大于 0 或关键成本缺失时贡献率为 null 并说明。
- 历史汇率：USD 成本直接使用；CNY 成本按订单保存的「1 USD = rate CNY」折为 USD，
  缺来源、日期或有效汇率即停止，不使用今日汇率、不默认按 1（Q-030）。
- 复用 T-101 展示/比率精度与 T-102 金额入口、四类口径与扣费范围表。
- 只读纯函数，无共享可变状态；CLI 入口见 python -m finance.bridge。
"""

from .bridge import calculate_profit_bridge
from .exchange import convert_cost, divide_exact
from .model import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW_COST,
    CONFIDENCE_STOPPED,
    DISPLAY_ONLY_NOTE,
    NATIVE_USD_NOTE,
    RATE_DIRECTION,
    SCOPE_NOTE,
    BridgeItem,
    BridgeResult,
    CostConversion,
    ErpComparison,
    ErpDifferenceComponent,
    ExchangeRateMetadata,
    RateImpact,
)
from .report import render_bridge_report

__all__ = [
    "CONFIDENCE_HIGH",
    "CONFIDENCE_LOW_COST",
    "CONFIDENCE_STOPPED",
    "DISPLAY_ONLY_NOTE",
    "NATIVE_USD_NOTE",
    "RATE_DIRECTION",
    "SCOPE_NOTE",
    "BridgeItem",
    "BridgeResult",
    "CostConversion",
    "ErpComparison",
    "ErpDifferenceComponent",
    "ExchangeRateMetadata",
    "RateImpact",
    "calculate_profit_bridge",
    "convert_cost",
    "divide_exact",
    "render_bridge_report",
]
