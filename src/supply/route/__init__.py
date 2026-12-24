"""标注建议审批路由（T-304，FR-023）。

计算通过的补货建议按 CNY 货值档位标注 auto、approval 或 multi_approval：
- 低于 10000 为低档 → auto；10000 至 500000 含两端为中档 → approval（采购经理）；
  高于 500000 为高档 → multi_approval（采购经理 + 财务 + 负责人）。
  〔§9.2.4、Q-023、Q-039〕
- 按 CNY 原始金额比较，不做汇率折算，不用展示舍入后的值比较。〔Q-023、Q-031〕
- 档位首版固定并记录版本，调整随 FR-039。〔Q-007、Q-023〕
- auto 仅表示补货建议本身无需审批链，不授予采购执行权；PO 仍按 FR-027 审批。
  〔Q-022、C-09〕
- 货值缺失、无法解析、非有限或为负时不给出路由（返回 None），交由 FR-020 停止。
- 只读标注，无副作用。金额使用 Decimal 定点运算，禁止从浮点构造（ADR-0002）。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum

#: 档位规则的首版版本号（Q-007、Q-023：首版固定并记录版本，调整随 FR-039）。
ROUTE_POLICY_VERSION = "supply_route_v1.0"

#: 低档上界（不含）：低于 10000 CNY 为低档（Q-023）。
LOW_TIER_MAX_CNY = Decimal("10000")

#: 中档上界（含）：10000 至 500000 CNY 含两端为中档（Q-023）。
MIDDLE_TIER_MAX_CNY = Decimal("500000")


class ApprovalRoute(StrEnum):
    """审批路由标注（FR-023 输出，L1229）。"""

    AUTO = "auto"
    APPROVAL = "approval"
    MULTI_APPROVAL = "multi_approval"


@dataclass(frozen=True)
class RouteDecision:
    """一次路由标注的结果：路由、档位规则版本与原始货值。"""

    route: ApprovalRoute
    policy_version: str
    cargo_value_cny: Decimal


def decide_approval_route(
    cargo_value_cny: Decimal | int | str | None,
) -> RouteDecision | None:
    """按 CNY 原始货值标注补货建议的审批路由。

    - ``None``（缺失）、无法解析的文本、非有限值（NaN/Infinity）或负值返回
      ``None``，由调用方按 FR-020 停止并给出可读原因。
    - ``float`` 与 ``bool`` 输入按 ADR-0002「禁止从浮点构造金额」直接拒绝。
    - ``int`` 与十进制文本按精确值解析，不经过二进制浮点。
    """
    if cargo_value_cny is None:
        return None
    if isinstance(cargo_value_cny, (float, bool)):
        raise TypeError(
            "货值必须以 Decimal、int 或十进制文本提供，禁止浮点构造金额（ADR-0002）"
        )
    value = cargo_value_cny
    if not isinstance(value, Decimal):
        try:
            value = Decimal(value)
        except (InvalidOperation, ValueError):
            return None
    if not value.is_finite() or value < Decimal(0):
        return None
    if value < LOW_TIER_MAX_CNY:
        route = ApprovalRoute.AUTO
    elif value <= MIDDLE_TIER_MAX_CNY:
        route = ApprovalRoute.APPROVAL
    else:
        route = ApprovalRoute.MULTI_APPROVAL
    return RouteDecision(
        route=route,
        policy_version=ROUTE_POLICY_VERSION,
        cargo_value_cny=value,
    )


__all__ = [
    "ApprovalRoute",
    "LOW_TIER_MAX_CNY",
    "MIDDLE_TIER_MAX_CNY",
    "ROUTE_POLICY_VERSION",
    "RouteDecision",
    "decide_approval_route",
]
