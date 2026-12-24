"""finance.basis —— FR-042 四类金额口径。

把订单额、净实收、贡献利润、结算四类口径分开定义，每个「利润」附扣费范围表
并标注已扣、未扣与未知，未知项不按 0 处理（FR-042）。
Agent 口径与 ERP 口径两套定义各自保留，名称相似不足以互推（Q-036、§3.3 L158）。
"""

from .definitions import (
    AGENT_FORMULA_FIELDS,
    ERP_FORMULA_FIELDS,
    FAMILY_AGENT,
    FAMILY_ERP,
    REPORT_CURRENCY_DEFAULT,
    SCOPE_CONTRIBUTION,
    SCOPE_NET_RECEIVED,
    SCOPE_ORDER_AMOUNT,
    SCOPE_SETTLEMENT,
    SETTLEMENT_FIELDS,
)
from .engine import build_basis_report
from .model import (
    AmountField,
    BasisReport,
    DeductionItem,
    DeductionStatus,
    DeductionTable,
    ExchangeRate,
    FieldDefinition,
    ScopeResult,
)
from .report import render_report

__all__ = [
    "AGENT_FORMULA_FIELDS",
    "ERP_FORMULA_FIELDS",
    "AmountField",
    "BasisReport",
    "DeductionItem",
    "DeductionStatus",
    "DeductionTable",
    "ExchangeRate",
    "FAMILY_AGENT",
    "FAMILY_ERP",
    "FieldDefinition",
    "REPORT_CURRENCY_DEFAULT",
    "SCOPE_CONTRIBUTION",
    "SCOPE_NET_RECEIVED",
    "SCOPE_ORDER_AMOUNT",
    "SCOPE_SETTLEMENT",
    "SETTLEMENT_FIELDS",
    "ScopeResult",
    "build_basis_report",
    "render_report",
]
