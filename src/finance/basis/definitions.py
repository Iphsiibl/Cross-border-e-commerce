"""四类口径与两套贡献利润的既知定义。

依据 FR-042 处理规则、Q-036（D-003 双口径保留）与 §3.3 L158
（名称相似不足以跨表关联）：Agent 口径与 ERP 口径各自定义、
各自扣费范围表，名称相似不足以互推。
"""

from dataclasses import dataclass

SCOPE_ORDER_AMOUNT = "订单额"
SCOPE_NET_RECEIVED = "净实收"
SCOPE_CONTRIBUTION = "贡献利润"
SCOPE_SETTLEMENT = "结算"

FAMILY_AGENT = "Agent 口径"
FAMILY_ERP = "ERP 口径"

REPORT_CURRENCY_DEFAULT = "USD"

# Agent 口径贡献利润的既知扣减项（FR-042/FR-043）
AGENT_FORMULA_FIELDS = ("折扣", "退款", "商品成本", "平台费", "履约费", "广告费")
AGENT_COST_FIELDS = ("商品成本", "平台费", "履约费", "广告费")

# ERP 口径贡献利润的既知扣减项（Q-036 假设公式：已收款 − 退款 − 平台费 − 商品成本）
ERP_FORMULA_FIELDS = ("退款", "平台费", "商品成本")
ERP_COST_FIELDS = ("平台费", "商品成本")

# 结算口径可能出现的字段（FR-042：结算 = 平台应付或实付）
SETTLEMENT_FIELDS = ("结算金额", "平台应付", "平台实付")

# 推算收款所需的基础字段（收款未提供时按标价销售 − 折扣推算）
DERIVATION_FIELDS = ("标价销售", "折扣", "收款", "已收款")

# ERP 口径公式为完整已知公式：不在公式内的费用按定义不含此项（未扣）。
# Agent 口径首批公式之外的费用缺字段定义时标未知（ACC-027：管理费与头程为未知）。
AGENT_CLOSED_WORLD = False
ERP_CLOSED_WORLD = True


@dataclass(frozen=True)
class ScopeMeta:
    """口径的静态定义、公式与扣费范围表标题。"""

    definition: str
    formula: str
    table_title: str
    closed_world: bool = False


SCOPE_META: dict[tuple[str, str | None], ScopeMeta] = {
    (SCOPE_ORDER_AMOUNT, None): ScopeMeta(
        definition="反映商品交易规模，不等同于净实收或银行到账。",
        formula="订单额 = 标价销售。",
        table_title="订单额",
    ),
    (SCOPE_NET_RECEIVED, None): ScopeMeta(
        definition="净实收 = 收款 − 已退款；收款未提供时按标价销售 − 折扣推算。",
        formula="净实收 = 收款 − 已退款。",
        table_title="净实收",
    ),
    (SCOPE_CONTRIBUTION, FAMILY_AGENT): ScopeMeta(
        definition="按 Agent 口径定义减直接成本。",
        formula="贡献利润（Agent 口径）= 净销售 − 商品成本 − 平台费 − 履约费 − 广告费。",
        table_title="贡献利润·Agent 口径",
        closed_world=AGENT_CLOSED_WORLD,
    ),
    (SCOPE_CONTRIBUTION, FAMILY_ERP): ScopeMeta(
        definition="按 ERP 口径定义减直接成本。",
        formula="贡献利润（ERP 口径）= 已收款 − 退款 − 平台费 − 商品成本。",
        table_title="贡献利润·ERP 口径",
        closed_world=ERP_CLOSED_WORLD,
    ),
    (SCOPE_SETTLEMENT, None): ScopeMeta(
        definition="平台应付或实付。",
        formula="结算 = 结算金额（平台应付或实付）。",
        table_title="结算",
    ),
}

SCOPE_ORDER = (
    (SCOPE_ORDER_AMOUNT, None),
    (SCOPE_NET_RECEIVED, None),
    (SCOPE_CONTRIBUTION, FAMILY_AGENT),
    (SCOPE_CONTRIBUTION, FAMILY_ERP),
    (SCOPE_SETTLEMENT, None),
)
