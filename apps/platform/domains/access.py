"""业务岗位为独立的显式授权。模拟仓授权与真实 ERP 映射互不替代。"""
from accounts import grants
from accounts.models import DEMO_ROLE
from workspaces.models import Workspace

from .models import Assignment


SUPPLY = {"planner": "计划员", "buyer": "采购员", "manager": "采购经理",
          "controller": "财务审批", "director": "负责人", "stock_reader": "库存查阅"}
MARKET = {"operator": "运营"}
CAMPAIGNS = {**MARKET, "ads_lead": "广告负责人"}
CARE = {"service": "客服", "knowledge": "知识维护", "safety": "安全负责人", "care_admin": "客服管理员"}
ROLES = {**SUPPLY, **CAMPAIGNS, **CARE}
WAREHOUSES = ["CN", "OVERSEAS", "FBA"]


def covered(scope, shop):
    """演练只提供明确指定的合成仓组。业务环境须同时满足本机和 ERP 三个店仓组合。"""
    if scope.workspace.kind == Workspace.Kind.DEMO:
        return scope.workspace.code == "DEMO" and shop.code == "US-01"
    pairs = grants.visible_warehouses(scope).filter(shop=shop).values_list("warehouse__code", flat=True)
    return set(WAREHOUSES) <= set(pairs)


def latest(shop):
    rows = Assignment.objects.filter(shop=shop).order_by("id")
    return {row.member_id: row for row in rows}


def care_roles(workspace, shop, member):
    if (workspace.kind != Workspace.Kind.DEMO or workspace.code != "DEMO"
            or shop.code != "US-01" or shop.site != "US"):
        return []
    return [r for r in CARE if r != "care_admin" or "admin" in member.roles]


def active(scope, shop, row):
    if row is None or row.member_revision != scope.membership.revision:
        return []
    roles = list(row.roles)
    if set(roles).intersection(SUPPLY) and (row.warehouses != WAREHOUSES or not covered(scope, shop)):
        roles = [r for r in roles if r not in SUPPLY]
    available = care_roles(scope.workspace, shop, scope.membership)
    return [r for r in roles if r not in CARE or r in available]


def roster(scope, shop):
    from dataclasses import replace
    from accounts.models import WorkspaceMembership

    result = {}
    assignments = latest(shop)
    people = WorkspaceMembership.objects.filter(
        workspace=scope.workspace, shops=shop, is_active=True,
        account__user__is_active=True, account__is_active=True,
    ).exclude(role=DEMO_ROLE).select_related("account__user")
    for member in people:
        roles = active(replace(scope, membership=member), shop, assignments.get(member.pk))
        if roles:
            result[member.account.user.username] = roles
    return result


def options(scope):
    if not grants.is_manager(scope):
        raise PermissionError
    rows = []
    for member in grants.members(scope):
        if member.role == DEMO_ROLE or member.pk == scope.membership.pk:
            continue
        for shop in member.shops.all():
            if shop.workspace_id != scope.workspace.pk:
                continue
            last = Assignment.objects.filter(shop=shop, member=member).order_by("-revision").first()
            valid = last and last.member_revision == member.revision
            rows.append(dict(username=member.account.user.username, shop=shop.code,
                             care=care_roles(scope.workspace, shop, member),
                             revision=last.revision if last else 0, roles=last.roles if valid else [],
                             warehouses=last.warehouses if valid else [], stale=bool(last and not valid)))
    return dict(options=ROLES, warehouses=WAREHOUSES, supply=list(SUPPLY), care=list(CARE), members=rows)


def assign(scope, data):
    if not grants.is_manager(scope):
        raise PermissionError
    if set(data) != {"username", "shop", "revision", "roles", "warehouses", "reason"}:
        raise ValueError
    roles, reason = data["roles"], data["reason"]
    if (not isinstance(roles, list) or not all(isinstance(r, str) and r in ROLES for r in roles)
            or len(set(roles)) != len(roles) or type(data["revision"]) is not int
            or not isinstance(reason, str) or not 0 < len(reason.strip()) <= 300
            or not isinstance(data["username"], str) or not isinstance(data["shop"], str)):
        raise ValueError
    expected = WAREHOUSES if set(roles).intersection(SUPPLY) else []
    if data["warehouses"] != expected:
        raise ValueError
    target = grants.members(scope).filter(account__user__username=data["username"],
                                         account__is_active=True, account__user__is_active=True).first()
    if not target or target.pk == scope.membership.pk or target.role == DEMO_ROLE:
        raise PermissionError
    shop = target.shops.filter(workspace=scope.workspace, code=data["shop"]).first()
    if not shop or not set(roles).intersection(CARE).issubset(care_roles(scope.workspace, shop, target)):
        raise PermissionError
    previous = Assignment.objects.filter(shop=shop, member=target).order_by("-revision").first()
    if (previous.revision if previous else 0) != data["revision"]:
        raise Conflict
    Assignment.objects.create(member=target, member_revision=target.revision, shop=shop,
                              revision=data["revision"] + 1, roles=roles, warehouses=expected,
                              actor=scope.identity.actor, reason=reason.strip())


class Conflict(Exception):
    """页面版本或同一操作键已经变化。"""
