"""本机平台 HTTP 接口。

响应只返回可读结论：不带口令、口令摘要、内部堆栈与内部配置。
"""

from __future__ import annotations

import json

from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from accounts import providers, services
from workspaces.services import WorkspaceNotConfigured


class BadRequest(Exception):
    """请求正文不合法。"""


def _json(payload: dict, status: int = 200) -> JsonResponse:
    return JsonResponse(payload, status=status, json_dumps_params={"ensure_ascii": False})


def _error(code: str, detail: str, status: int, errors: list[str] | None = None) -> JsonResponse:
    payload: dict = {"code": code, "detail": detail}
    if errors:
        payload["errors"] = errors
    return _json(payload, status=status)


def _read_payload(request) -> dict:
    raw = request.body
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadRequest("请求正文不是合法 JSON。") from exc
    if not isinstance(data, dict):
        raise BadRequest("请求正文必须是 JSON 对象。")
    return data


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
