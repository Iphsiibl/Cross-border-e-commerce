"""finance.match —— 结算匹配快照与差异表（FR-048 / T-104）。

- 匹配键：订单号 + 交易类型 + 币种 + 周期；匹配键任一字段缺失即列为未匹配并说明原因。
- 一致性快照：取数前按观察截点创建；同一截点重复创建返回同一标识，快照不可变，
  截点后新进调整只进入下一截点（Q-035）。
- 先确认结算金额符号语义（收 / 扣），缺省时对账停止并提示需确认，不猜测；
  金额大小按符号语义定号，差额 = 实际 − 预期。
- 一单多次结算 / 退款时标记 row_expansion_flag=True，按明细逐条比较并避免重复计费，
  不用结算总额直接减订单额。
- 差异表每条含原单号、原记录 ID、预期、实际、差额、单位与费率版本；
  缺费率版本只标「待核对」。
- 对账阶段并排展示 Agent 贡献利润与 ERP 销售利润汇总（Q-036、ACC-315），
  已收款与折后金额无法对齐时标「不可比，待核对」。
- 只读；金额遵循 ADR-0002 合约（整数按分币、文本与 Decimal 按主单位、拒绝浮点）。
"""

from .compare import AGENT_BASIS, ERP_BASIS, compare_profit_bases
from .model import (
    INCOMPARABLE_MARK,
    MATCH_KEY_FIELDS,
    PENDING_REVIEW_MARK,
    SIGN_DEDUCTION,
    SIGN_RECEIPT,
    VALID_SIGN_SEMANTICS,
    BasisColumn,
    BasisComponent,
    DifferenceRow,
    ErpProfitSummary,
    MatchedDetail,
    OrderDetail,
    ProfitBasisComparison,
    ReconciliationResult,
    ReconciliationSnapshot,
    RowExpansionEntry,
    SettlementDetail,
    UnmatchedDetail,
)
from .reconcile import reconcile_snapshot
from .snapshot import ReconciliationStore

__all__ = [
    "AGENT_BASIS",
    "ERP_BASIS",
    "INCOMPARABLE_MARK",
    "MATCH_KEY_FIELDS",
    "PENDING_REVIEW_MARK",
    "SIGN_DEDUCTION",
    "SIGN_RECEIPT",
    "VALID_SIGN_SEMANTICS",
    "BasisColumn",
    "BasisComponent",
    "DifferenceRow",
    "ErpProfitSummary",
    "MatchedDetail",
    "OrderDetail",
    "ProfitBasisComparison",
    "ReconciliationResult",
    "ReconciliationSnapshot",
    "ReconciliationStore",
    "RowExpansionEntry",
    "SettlementDetail",
    "UnmatchedDetail",
    "compare_profit_bases",
    "reconcile_snapshot",
]
