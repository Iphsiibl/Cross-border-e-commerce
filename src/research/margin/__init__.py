"""选品利润测算（T-206 / FR-010）。

公开接口：
- ``estimate_margin``：输入售价、成本、尺寸档、类目、站点、运费、税率与费率表，
  返回佣金、FBA 配送费、仓储费、运费、关税、总费用、净利润与利润率；
- ``FbaFeeTable`` / ``FbaFeeEntry``：带站点、类目、尺寸档与生效期标记的费率表；
- ``MarginEstimate``：不可变结果，含展示值、缺失说明与 T-207 利润维度输入转换；
- ``MarginStatus`` / ``InvalidMarginInput``：状态与非法输入错误。

口径：
- 首版仅支持站点 US、币种 USD；佣金默认 15%、最低 0.30 USD 并标注估算；
- 缺适用费率表时不认定实际利润，只输出可算项并说明缺失；
- 售价或成本缺失时请求补充，不使用默认值；29.99 / 8.50 仅用于明确选择的
  示例测算并标注假设（example_only=True，不触发真实推荐）；
- 售价为 0 时利润率留空并说明分母为 0；只读无副作用，可并发调用。
"""

from .calculator import estimate_margin
from .fees import FbaFeeEntry, FbaFeeTable, find_fee_entry, parse_iso_date
from .models import (
    COMMISSION_ESTIMATE_NOTE,
    COMMISSION_RATE,
    DEFAULT_MARGIN_CURRENCY,
    DEFAULT_MARGIN_SITE,
    EXAMPLE_COST,
    EXAMPLE_NOTE,
    EXAMPLE_PRICE,
    MINIMUM_COMMISSION,
    SIZE_TIERS,
    SUPPORTED_MARGIN_CURRENCIES,
    SUPPORTED_MARGIN_SITES,
    InvalidMarginInput,
    MarginEstimate,
    MarginStatus,
)

__all__ = [
    "COMMISSION_ESTIMATE_NOTE",
    "COMMISSION_RATE",
    "DEFAULT_MARGIN_CURRENCY",
    "DEFAULT_MARGIN_SITE",
    "EXAMPLE_COST",
    "EXAMPLE_NOTE",
    "EXAMPLE_PRICE",
    "FbaFeeEntry",
    "FbaFeeTable",
    "InvalidMarginInput",
    "MINIMUM_COMMISSION",
    "MarginEstimate",
    "MarginStatus",
    "SIZE_TIERS",
    "SUPPORTED_MARGIN_CURRENCIES",
    "SUPPORTED_MARGIN_SITES",
    "estimate_margin",
    "find_fee_entry",
    "parse_iso_date",
]
