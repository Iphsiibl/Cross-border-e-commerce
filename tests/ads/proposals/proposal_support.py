"""T-402 测试使用的受控身份、投放事实与建议单请求夹具。

身份复用 T-301 的 ``ControlledIdentity``：广告负责人通过 ``approver_nodes``
中的广告审批节点获得审批权，业务角色不自动获批权（Q-013、Q-014、Q-015）。
"""

from __future__ import annotations

from datetime import date

from access.scope import ControlledIdentity, Role
from ads.metrics import AdFact
from ads.proposals import AdActionType, L2_APPROVAL_NODE, ProposalRequest


def make_identity(
    identity_id: str,
    *,
    nodes: tuple[str, ...] = (),
    role: Role = Role.PLANNER,
) -> ControlledIdentity:
    return ControlledIdentity(
        identity_id=identity_id,
        role=role,
        stores=frozenset({"STORE-A"}),
        approver_nodes=frozenset(nodes),
    )


def ads_operator(identity_id: str = "ads-operator") -> ControlledIdentity:
    """可发起广告建议的受控身份（无审批节点授权）。"""
    return make_identity(identity_id)


def ads_lead(identity_id: str = "ads-lead") -> ControlledIdentity:
    """获广告审批节点授权的广告负责人。"""
    return make_identity(identity_id, nodes=(L2_APPROVAL_NODE,), role=Role.BUYER)


def reader(identity_id: str = "ads-viewer") -> ControlledIdentity:
    """只读身份（viewer 上限为只读）。"""
    return make_identity(identity_id, role=Role.VIEWER)


def make_fact(
    *,
    currency: str | None = "USD",
    window: int | None = 7,
    campaign: str | None = "camp-a",
    spend_cents: int = 10000,
    sales_cents: int = 80000,
    impressions: int = 10000,
    clicks: int = 200,
    orders: int = 20,
    business_date: date | None = date(2026, 9, 20),
    store_id: str | None = "shop",
    site_id: str | None = "US",
    fact_id: str | None = None,
) -> AdFact:
    return AdFact(
        impressions=impressions,
        clicks=clicks,
        attributed_orders=orders,
        spend_cents=spend_cents,
        attributed_sales_cents=sales_cents,
        currency=currency,
        attribution_window_days=window,
        campaign_id=campaign,
        business_date=business_date,
        fact_id=fact_id,
        store_id=store_id,
        site_id=site_id,
    )


def make_proposal_request(
    action_type: AdActionType | str = AdActionType.BUDGET,
    **overrides,
) -> ProposalRequest:
    values = dict(
        question="活动 A 花费上升",
        action_type=action_type,
        target="活动 A",
        why="活动 A 花费上升且点击转化未同步增长，需要控制风险并继续观察",
        change="将活动 A 日预算从 100 USD 调整为 120 USD",
        observation_period="观察 7 天",
        stop_or_rollback_evidence="ACOS 超过 30% 或连续 3 天无归因订单时停止并回退原预算",
        attribution_window_days=7,
        currency="USD",
    )
    values.update(overrides)
    return ProposalRequest(**values)
