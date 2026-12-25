"""选品调研：关键词研究与供应商寻源（T-205 / FR-009、FR-011）。

公开接口：
- ``research_keywords``：种子关键词、目标站点、最大关键词数 → 带搜索量、
  竞争度、建议 CPC 与长尾标记的关键词列表及核心词 / 长尾词 / 低竞争词分组；
  建议词不可获取时使用预设扩展词兜底并逐条标识「预设扩展词」（ACC-115～117）；
- ``estimate_competition_level``：按词长估算竞争度（英文空白分词计数 >=5 low、
  >=3 medium、否则 high；中文 unknown）；
- ``source_suppliers``：产品名、目标价格区间、MOQ 与平台 → 按价格升序的
  供应商列表与价格区间；跨币种保留原报价，仅在同规格同计价单位且有可追溯
  汇率时折成目标币种统一排序并标注汇率来源，否则按币种分组展示（ACC-120、121）。

已确认口径：Q-006（作为 FR-003 依赖纳入）、Q-016（首版仅使用获准离线样本）、
Q-021（词长与跨币种比较）、Q-142～Q-145（MOQ/最低金额含端点、供应商身份域、
汇率方向与追溯要素、合规未知处理）。

汇率留痕：只要汇率实际参与了目标价格区间筛选，结果均以 ``exchange_rate``
（ExchangeRateInfo：来源、日期、方向）与说明保留依据，覆盖单币种、统一排序
与按币种分组三种结果；未使用汇率的路径保持为空。

未在规格中明确的当前假设（待确认，详见文档字符串与交付说明）：
- 长尾词定义为英文词数 >=3（中文词长未知，不判长尾）；
- 关键词与供应商置信度：建议词离线样本可用 High、预设兜底 Low；供应商匹配
  完整 High、跨币种分组 Medium、无匹配/样本不可读 Low；
- 目标价格区间须带币种（默认 USD）；缺可追溯汇率时无法与目标区间比较的
  币种报价保留并说明，不因缺依据剔除；
- 关键词建议样本可用且种子词为空数组时按合法零结果处理（不走预设兜底），
  待业务确认「空数组算不可获取还是零结果」；
- FR-011 本身不按供应商去重（保留每条报价，supplier_id 供 FR-012 去重）；
- 同价报价按样本顺序稳定排序；整数报价按原值解释（非分币拆分）。
"""

from .keywords import estimate_competition_level, research_keywords
from .models import (
    COMPARISON_EMPTY,
    COMPARISON_GROUPED_BY_CURRENCY,
    COMPARISON_SINGLE_CURRENCY,
    COMPARISON_UNIFIED_CURRENCY,
    COMPETITION_HIGH,
    COMPETITION_LOW,
    COMPETITION_MEDIUM,
    COMPETITION_UNKNOWN,
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    DEFAULT_MAX_KEYWORDS,
    PLATFORM_CURRENCIES,
    PRESET_KEYWORD_LABEL,
    SUGGESTION_DATA_SOURCE,
    SUPPLIER_DATA_SOURCE,
    SUPPORTED_CURRENCIES,
    SUPPORTED_PLATFORMS,
    CurrencyGroup,
    ExchangeRate,
    ExchangeRateInfo,
    Keyword,
    KeywordGroups,
    KeywordResearchResult,
    PriceRange,
    SourcingDataError,
    SourcingError,
    SourcingInputError,
    Supplier,
    SupplierSourcingResult,
)
from .suppliers import source_suppliers

__all__ = [
    "COMPARISON_EMPTY",
    "COMPARISON_GROUPED_BY_CURRENCY",
    "COMPARISON_SINGLE_CURRENCY",
    "COMPARISON_UNIFIED_CURRENCY",
    "COMPETITION_HIGH",
    "COMPETITION_LOW",
    "COMPETITION_MEDIUM",
    "COMPETITION_UNKNOWN",
    "CONFIDENCE_HIGH",
    "CONFIDENCE_LOW",
    "CONFIDENCE_MEDIUM",
    "DEFAULT_MAX_KEYWORDS",
    "PLATFORM_CURRENCIES",
    "PRESET_KEYWORD_LABEL",
    "SUGGESTION_DATA_SOURCE",
    "SUPPLIER_DATA_SOURCE",
    "SUPPORTED_CURRENCIES",
    "SUPPORTED_PLATFORMS",
    "CurrencyGroup",
    "ExchangeRate",
    "ExchangeRateInfo",
    "Keyword",
    "KeywordGroups",
    "KeywordResearchResult",
    "PriceRange",
    "SourcingDataError",
    "SourcingError",
    "SourcingInputError",
    "Supplier",
    "SupplierSourcingResult",
    "estimate_competition_level",
    "research_keywords",
    "source_suppliers",
]
