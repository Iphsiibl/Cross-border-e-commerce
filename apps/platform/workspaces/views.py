"""工作区范围内的读取面：工作区、店铺、仓库与汇总。

所有读取都按服务端会话与账号的工作区成员关系过滤：先按工作区过滤，再计数，
越权时不返回记录内容与汇总数（Q-038、Q-242）。
"""

from __future__ import annotations

from accounts import services
from accounts.http import (
    BadRequest,
    error_response as _error,
    json_response as _json,
    protected,
    read_payload as _read_payload,
)
from accounts.models import WorkspaceMembership
from workspaces import services as workspace_services
from workspaces.models import Shop
from workspaces.services import WorkspaceNotConfigured

WORKSPACE_VALUE_KEYS = (
    "code",
    "display_name",
    "site",
    "timezone",
    "currency",
    "source_label",
    "shop_code",
    "shop_display_name",
)


@protected
def workspace_collection(request):
    """工作区集合：GET 读取本账号所属的工作区，POST 建立第二个工作区。"""
    if request.method == "GET":
        return _list_workspaces(request)
    if request.method == "POST":
        return _create_workspace(request)
    return _error("method_not_allowed", "不支持的请求方法。", 405)


def _list_workspaces(request):
    scope = request.platform_scope
    memberships = (
        WorkspaceMembership.objects.filter(account=scope.membership.account, is_active=True)
        .select_related("workspace")
        .order_by("workspace__code")
    )
    items = [
        {
            "code": membership.workspace.code,
            "display_name": membership.workspace.display_name,
            "kind": membership.workspace.kind,
            "kind_label": membership.workspace.kind_label,
            "role": membership.role,
            "role_label": membership.role_label,
        }
        for membership in memberships
    ]
    return _json({"items": items, "total": len(items)})


def _create_workspace(request):
    scope = request.platform_scope
    try:
        payload = _read_payload(request)
    except BadRequest as exc:
        return _error("invalid_input", str(exc), 400)
    kind = str(payload.get("workspace_kind") or payload.get("kind") or "").strip().lower()
    provided = {
        key: payload.get(key) for key in WORKSPACE_VALUE_KEYS if payload.get(key) not in (None, "")
    }
    try:
        result = services.create_workspace_for_admin(scope, kind=kind, provided=provided)
    except services.RoleNotPermitted as exc:
        return _error("role_not_permitted", str(exc), 403)
    except services.DuplicateWorkspace as exc:
        return _error("workspace_exists", str(exc), 409)
    except WorkspaceNotConfigured as exc:
        return _error("workspace_not_configured", str(exc), 400)
    except services.InvalidSetup as exc:
        return _error("invalid_input", "输入不合法。", 400, errors=exc.errors)
    return _json(result.to_payload(), status=201)


@protected
def workspace_detail(request, workspace_code):
    """单个工作区。显式指定他人工作区时按越权拒绝。"""
    scope = request.platform_scope
    payload = scope.workspace.to_payload()
    payload["role"] = scope.role
    payload["role_label"] = scope.role_label
    return _json(payload)


@protected
def shop_list(request):
    """本工作区的店铺集合与计数。"""
    scope = request.platform_scope
    shops = workspace_services.list_shops(scope.workspace)
    return _json({"items": [shop.to_payload() for shop in shops], "total": len(shops)})


@protected
def workspace_shop_list(request, workspace_code):
    """按显式工作区编号读取店铺。编号不属于本账号时按越权拒绝。"""
    scope = request.platform_scope
    shops = workspace_services.list_shops(scope.workspace)
    return _json({"items": [shop.to_payload() for shop in shops], "total": len(shops)})


@protected
def shop_detail(request, code):
    """店铺详情。属于其他工作区的店铺按越权拒绝，不存在时返回 404。"""
    scope = request.platform_scope
    shop = workspace_services.shop_in_workspace(scope.workspace, code)
    if shop is None:
        if Shop.objects.filter(code=code).exists():
            services.log_scope_denial(request, services.SCOPE_DENIED_DETAIL)
            return _error(
                services.WORKSPACE_SCOPE_DENIED_CODE, services.SCOPE_DENIED_DETAIL, 403
            )
        return _error("not_found", "该店铺不存在。", 404)
    return _json(shop.to_payload())


@protected
def warehouse_list(request):
    """本工作区的仓库集合与计数。

    本任务只落地仓库读取面，平台不预置任何仓库记录；仓库与店仓的授权由后续任务交付。
    """
    scope = request.platform_scope
    warehouses = workspace_services.list_warehouses(scope.workspace)
    return _json(
        {"items": [warehouse.to_payload() for warehouse in warehouses], "total": len(warehouses)}
    )


@protected
def summary(request):
    """本工作区的汇总数。记录资源由后续任务承接，本版不返回记录数。"""
    scope = request.platform_scope
    shops = workspace_services.list_shops(scope.workspace)
    memberships = (
        WorkspaceMembership.objects.filter(workspace=scope.workspace, is_active=True)
        .select_related("account")
        .order_by("account_id")
    )
    enabled_accounts = sum(1 for item in memberships if item.account.is_active)
    return _json(
        {
            "workspace": scope.workspace.to_payload(),
            "shops": len(shops),
            "accounts": enabled_accounts,
        }
    )
