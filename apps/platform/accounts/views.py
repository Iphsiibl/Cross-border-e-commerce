"""本机平台 HTTP 接口。

响应只返回可读结论：不带口令、口令摘要、内部堆栈与内部配置。
"""

from __future__ import annotations

from django.views.decorators.http import require_GET, require_POST

from accounts import providers, services
from accounts.http import (
    BadRequest,
    error_response as _error,
    json_response as _json,
    protected,
    read_payload as _read_payload,
)
from accounts import grants
from audit.models import AuthorizationEvent
from workspaces.services import WorkspaceNotConfigured


@require_GET
def health(request):
    """存活检查。不返回任何工作区、店铺或账号信息。"""
    return _json({"status": "ok", "service": "platform"})


@require_GET
def setup_status(request):
    """首次创建入口是否仍然开放。"""
    exists = services.local_admin_exists()
    return _json({"setup_required": not exists, "admin_exists": exists})


@require_POST
def setup(request):
    """首次创建本地管理员，并选择演示或业务工作区。"""
    try:
        payload = _read_payload(request)
    except BadRequest as exc:
        return _error("invalid_input", str(exc), 400)
    try:
        result = services.create_first_admin(
            username=str(payload.get("username") or ""),
            password=str(payload.get("password") or ""),
            workspace_kind=str(payload.get("workspace_kind") or ""),
        )
    except services.AdminAlreadyExists as exc:
        return _error("admin_exists", str(exc), 409)
    except WorkspaceNotConfigured as exc:
        return _error("workspace_not_configured", str(exc), 400)
    except services.InvalidSetup as exc:
        return _error("invalid_input", "输入不合法。", 400, errors=exc.errors)
    body = result.identity.to_payload()
    body["workspace_kind"] = result.workspace_kind
    return _json(body, status=201)


@require_POST
def login(request):
    """用本地口令登录。口令不正确时不建立会话。"""
    try:
        payload = _read_payload(request)
    except BadRequest as exc:
        return _error("invalid_input", str(exc), 400)
    try:
        identity = services.login_with_password(
            request,
            username=str(payload.get("username") or ""),
            password=str(payload.get("password") or ""),
        )
    except services.InvalidCredentials as exc:
        return _error("invalid_credentials", str(exc), 401)
    except WorkspaceNotConfigured as exc:
        return _error("workspace_not_configured", exc.message, 403)
    except services.AccountNotProvisioned as exc:
        return _error("account_not_provisioned", str(exc), 403)
    return _json(identity.to_payload())


@require_POST
def logout(request):
    """退出。服务端会话立即失效。"""
    services.logout_session(request)
    return _json({"status": "logged_out"})


@require_GET
def current_session(request):
    """受保护入口：返回当前会话的身份、工作区、店铺与来源。"""
    if not request.user.is_authenticated:
        return _error("authentication_required", "请先登录后再访问受保护入口。", 401)
    try:
        identity = services.identity_for(request.user)
    except WorkspaceNotConfigured as exc:
        return _error("workspace_not_configured", exc.message, 403)
    except services.AccountNotProvisioned as exc:
        return _error("account_not_provisioned", str(exc), 403)
    return _json(identity.to_payload())


@require_GET
def third_party_status(request):
    """第三方登录扩展点状态。本版不启用任何外部身份提供方。"""
    return _json({"enabled": providers.is_enabled(), "providers": sorted(providers.enabled_providers())})


@protected
def account_collection(request):
    """账号集合：GET 读取本工作区的账号，POST 建立账号。

    账号列表与账号计数取同一集合：只统计本工作区的启用账号，已停用账号不计入
    计数，默认不显示；可另开含停用账号的开关（Q-245）。
    """
    if request.method == "GET":
        return _list_accounts(request)
    if request.method == "POST":
        return _write_account(request, "create")
    return _error("method_not_allowed", "不支持的请求方法。", 405)


def _list_accounts(request):
    scope = request.platform_scope
    manager = grants.is_manager(scope)
    allowed = None if manager else set(grants.visible_shops(scope).values_list("code", flat=True))
    if not manager and not allowed:
        return _error("scope_denied", "缺少店铺授权。", 403)
    include_disabled = request.GET.get("include_disabled", "").lower() in {"1", "true", "yes", "on"}
    items = [grants.describe(m, manager=manager, allowed=allowed) for m in grants.members(scope)]
    enabled = [item for item in items if item["enabled"]]
    return _json({"items": items if include_disabled else enabled, "total": len(enabled)})


@require_GET
@protected
def account_detail(request, username):
    scope = request.platform_scope
    member = grants.members(scope).filter(account__user__username=username).first()
    if not member:
        return _error("account_denied", "无法访问该账号。", 403)
    manager = grants.is_manager(scope)
    allowed = None if manager else set(grants.visible_shops(scope).values_list("code", flat=True))
    return _json(grants.describe(member, manager=manager, allowed=allowed))


@require_GET
@protected
def grant_options(request):
    scope = request.platform_scope
    if not grants.is_manager(scope):
        return _error("role_not_permitted", "缺少管理权限。", 403)
    # 配置目录只提供本工作区的编号，不赋予业务明细访问权。
    return _json({
        "shops": list(scope.workspace.shops.values_list("code", flat=True)),
        "warehouses": list(scope.workspace.warehouses.values_list("code", flat=True)),
    })


@require_GET
@protected
def account_audit(request, username):
    scope = request.platform_scope
    if not grants.is_manager(scope):
        return _error("role_not_permitted", "缺少管理权限。", 403)
    if not grants.members(scope).filter(account__user__username=username).exists():
        return _error("account_denied", "无法访问该账号。", 403)
    items = AuthorizationEvent.objects.filter(workspace=scope.workspace, object_id=username).values(
        "actor", "time", "object_id", "action", "version", "success", "reason",
    )
    return _json({"items": list(items)})


@require_POST
@protected
def update_account(request, username, action):
    return _write_account(request, action, username)


def _write_account(request, action, username=None):
    try:
        payload = _read_payload(request)
        if username is None:
            name = payload.get("username")
            username = name.strip() if isinstance(name, str) else ""
        result = grants.mutate(request.platform_scope, action, username, payload)
    except BadRequest as exc:
        return _error("invalid_input", str(exc), 400)
    except grants.Rejected as exc:
        return _error(exc.code, str(exc), exc.status)
    return _json(result, status=201 if action == "create" else 200)


@require_POST
@protected
def switch_identity(request):
    """身份切换入口。

    本版不提供身份切换：切换到演示身份或演示工作区的请求一律被拒绝，
    不建立目标身份的会话，也不返回目标工作区的店铺、记录与汇总数（ACC-532）。
    """
    scope = request.platform_scope
    try:
        payload = _read_payload(request)
    except BadRequest as exc:
        return _error("invalid_input", str(exc), 400)
    try:
        services.switch_identity(scope, target_username=str(payload.get("username") or ""))
    except services.WorkspaceScopeDenied as exc:
        services.log_scope_denial(request, str(exc))
        return _error(services.WORKSPACE_SCOPE_DENIED_CODE, str(exc), 403)
    except services.IdentitySwitchNotAvailable as exc:
        return _error("identity_switch_not_available", str(exc), 403)
    return _error("identity_switch_not_available", "本版本不提供身份切换入口。", 403)
