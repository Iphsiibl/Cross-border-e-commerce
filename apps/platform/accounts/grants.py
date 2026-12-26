"""本机账号授权。变更与审计共用事务，外部授权映射只读。"""
from __future__ import annotations

from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import Exists, F, OuterRef, Q

from accounts import services
from accounts.models import AccountProfile, DEMO_ROLE, ErpGrant, WarehouseGrant, WorkspaceMembership
from audit.models import AuthorizationEvent
from workspaces.models import Shop, Warehouse


class Rejected(Exception):
    def __init__(self, code: str, detail: str, status: int = 400):
        super().__init__(detail)
        self.code = code
        self.status = status


def is_manager(scope: services.Scope) -> bool:
    return "manage" in services.actions_for(scope.membership.roles)


def visible_shops(scope: services.Scope):
    return scope.membership.shops.filter(workspace=scope.workspace).order_by("code")


def has_mapping(scope: services.Scope) -> bool:
    return ErpGrant.objects.filter(membership=scope.membership, shop__in=visible_shops(scope)).exists()


def visible_warehouses(scope: services.Scope):
    # 两侧均必须给同一账号、同一店仓组合授权。只授店铺永远匹配不到仓库。
    external = ErpGrant.objects.filter(
        membership=scope.membership, shop_id=OuterRef("shop_id"),
        warehouse_id=OuterRef("warehouse_id"),
    )
    return WarehouseGrant.objects.filter(
        Exists(external), membership=scope.membership, shop__in=visible_shops(scope),
        warehouse__workspace=scope.workspace,
    ).select_related("shop", "warehouse").order_by("shop__code", "warehouse__code")


def members(scope: services.Scope):
    rows = WorkspaceMembership.objects.filter(
        workspace=scope.workspace, is_active=True
    ).select_related("account__user", "workspace", "shop").prefetch_related("shops")
    if not is_manager(scope):
        shops = visible_shops(scope)
        rows = rows.filter(Q(shops__in=shops) | Q(initial_admin=True, shop__in=shops)).distinct()
    return rows.order_by("account_id")


def local_pairs(member: WorkspaceMembership):
    return WarehouseGrant.objects.filter(
        membership=member, shop__workspace=member.workspace, warehouse__workspace=member.workspace,
    ).values_list("shop__code", "warehouse__code").order_by("shop__code", "warehouse__code")


def describe(member: WorkspaceMembership, *, manager: bool, allowed: set[str] | None = None) -> dict:
    codes = sorted(s.code for s in member.shops.all() if s.workspace_id == member.workspace_id
                   and (allowed is None or s.code in allowed))
    data = {
        "username": member.account.user.username, "workspace": member.workspace.code,
        "role": member.role, "roles": member.roles,
        "role_label": "、".join(dict(AccountProfile.ROLE_CHOICES)[r] for r in member.roles),
        "builtin": member.role == DEMO_ROLE,
        "shop": member.shop.code if member.shop.code in codes else next(iter(codes), ""),
        "shop_codes": codes, "enabled": member.account.is_active and member.account.user.is_active,
    }
    if manager:
        data.update(revision=member.revision, warehouses=[
            {"shop": shop, "warehouse": warehouse} for shop, warehouse in local_pairs(member)
        ])
    return data


def _strings(values: object) -> list[str]:
    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
        raise Rejected("invalid_input", "角色和店铺须为有效编号列表。")
    return list(dict.fromkeys(values))


def _assignment(scope: services.Scope, data: dict, member: WorkspaceMembership | None):
    roles = _strings(data.get("roles", list(member.roles) if member else [data.get("role")]))
    if not roles or not set(roles) <= set(AccountProfile.Role.values):
        raise Rejected("invalid_input", "请选择有效的平台角色。")
    previous = list(member.shops.values_list("code", flat=True)) if member else [data.get("shop_code")]
    codes = _strings(data.get("shop_codes", previous))
    shops = {s.code: s for s in Shop.objects.filter(workspace=scope.workspace, code__in=codes)}
    if len(shops) != len(codes) or (not member and not shops):
        raise Rejected("invalid_input", "请绑定本工作区的有效店铺。")
    pairs = data.get("warehouses", [
        {"shop": s, "warehouse": w} for s, w in local_pairs(member) if s in shops
    ] if member else [])
    if not isinstance(pairs, list):
        raise Rejected("invalid_input", "请提供店仓组合列表。")
    targets = {}
    for pair in pairs:
        if (not isinstance(pair, dict) or not isinstance(pair.get("shop"), str)
                or pair["shop"] not in shops or not isinstance(pair.get("warehouse"), str)):
            raise Rejected("invalid_input", "仓库须绑定已授权的店铺。")
        warehouse = Warehouse.objects.filter(workspace=scope.workspace, code=pair["warehouse"]).first()
        if not warehouse:
            raise Rejected("invalid_input", "仓库不在本工作区。")
        targets[(pair["shop"], warehouse.code)] = (shops[pair["shop"]], warehouse)
    return roles, [shops[code] for code in codes], targets


def _apply(scope: services.Scope, action: str, username: str, data: dict):
    member = None
    if action != "create":
        member = WorkspaceMembership.objects.select_for_update().select_related("account__user").filter(
            workspace=scope.workspace, account__user__username=username, is_active=True,
        ).first()
        if not member:
            raise Rejected("account_denied", "无法访问该账号。", 403)
        if (type(data.get("revision")) is not int or member.revision != data["revision"]
                or not member.account.is_active):
            raise Rejected("revision_conflict", "账号已变更或停用，请刷新后重试。", 409)
        member.revision += 1
        if action == "disable":
            # 全局停用不能由仅管理其他工作区的人发起。
            if member.account.workspace_id != scope.workspace.pk:
                raise Rejected("account_denied", "请在账号所属工作区停用。", 403)
            member.account.is_active = member.account.user.is_active = False
            member.account.user.save(update_fields=["is_active"])
            member.account.save(update_fields=["is_active"])
            member.save(update_fields=["revision"])
            return member, action
        if member.role == DEMO_ROLE:
            raise Rejected("account_denied", "内置演示身份不允许重新配置。", 403)
        if not {"roles", "shop_codes", "warehouses"}.intersection(data):
            raise Rejected("invalid_input", "缺少授权变更。")

    roles, shops, targets = _assignment(scope, data, member)
    if member is None:
        if not any(data.get(key) == scope.workspace.code for key in services.WORKSPACE_CODE_KEYS):
            raise Rejected("invalid_input", "创建账号须显式指定工作区。")
        services._validate_username(username)
        password = data.get("password")
        if not isinstance(password, str):
            raise Rejected("invalid_input", "请输入口令。")
        user = services._create_user(username, password)
        profile = AccountProfile.objects.create(
            user=user, workspace=scope.workspace, role=roles[0], default_shop=shops[0],
        )
        member = WorkspaceMembership(account=profile, workspace=scope.workspace, shop=shops[0])
    else:
        if (set(member.shops.values_list("pk", flat=True)) - {s.pk for s in shops}
                or set(local_pairs(member)) - targets.keys()):
            action = "revoke"
        if shops:
            member.shop = shops[0]
        if member.account.workspace_id == scope.workspace.pk:
            member.account.role = roles[0]
            member.account.default_shop = member.shop
            member.account.save(update_fields=["role", "default_shop"])
    member.role, member.extra_roles = roles[0], roles[1:]
    member.save()
    member.shops.set(shops)
    WarehouseGrant.objects.filter(membership=member).delete()
    WarehouseGrant.objects.bulk_create([
        WarehouseGrant(membership=member, shop=s, warehouse=w) for s, w in targets.values()
    ])
    return member, action


def mutate(scope: services.Scope, action: str, username: str, data: dict) -> dict:
    """在锁内重验管理权限。内层保存点回退拒绝的操作，外层事务一并提交审计。"""
    failure = None
    try:
        with transaction.atomic():
            actor = WorkspaceMembership.objects.filter(pk=scope.membership.pk)
            if connection.vendor == "sqlite":
                # SQLite 无行锁，先获取写锁，避免两个延迟事务同时由读锁升级。
                actor.update(revision=F("revision"))
            current = actor.select_for_update().filter(
                is_active=True, account__is_active=True, account__user__is_active=True,
                workspace__is_active=True,
            ).first()
            try:
                with transaction.atomic():
                    if not current:
                        raise services.RoleNotPermitted("授权已失效。")
                    services.require_action(current, "manage")
                    member, action = _apply(scope, action, username, data)
                    result = describe(member, manager=True)
                    if action == "create":
                        result.update(workspace=scope.workspace.to_payload(), shop=member.shop.to_payload())
            except services.RoleNotPermitted as exc:
                failure = Rejected("role_not_permitted", str(exc), 403)
            except services.InvalidSetup as exc:
                failure = Rejected("invalid_input", str(exc))
            except IntegrityError:
                failure = Rejected("account_exists", "该账号标识已存在。", 409)
            except Rejected as exc:
                failure = exc
            reason = data.get("reason")
            if reason not in ("role_change", "scope_change", "onboarding", "offboarding"):
                reason = {"create": "账号创建", "change": "授权调整", "revoke": "授权撤销",
                          "disable": "账号停用"}[action]
            AuthorizationEvent.objects.create(
                workspace=scope.workspace, actor=scope.identity.actor,
                object_id=username if failure is None or failure.code == "account_exists" else (
                    username if action != "create" and WorkspaceMembership.objects.filter(
                        workspace=scope.workspace, account__user__username=username
                    ).exists() else "未建立"
                ),
                action=action, success=failure is None, reason=failure.code if failure else reason,
            )
    except DatabaseError as exc:
        raise Rejected("write_failed", "授权或审计写入失败，变更未提交。", 503) from exc
    if failure:
        raise failure
    return result
