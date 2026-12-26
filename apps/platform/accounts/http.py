"""受保护入口的共用 HTTP 约定。

- 会话优先：未登录一律 401，不返回任何内容与汇总数。
- 工作区作用域只按服务端会话与账号的工作区成员关系判定；请求参数、URL 路径、
  请求头与请求体里自报的工作区编号不得改变判定，越权一律 403 并共用同一原因码
  （Q-013、Q-242）。
- 错误响应只含可读原因码与说明，不含口令、口令摘要、会话凭据、内部堆栈与内部配置。
"""

from __future__ import annotations

import json
from functools import wraps

from django.http import JsonResponse

from accounts import services
from workspaces.services import WorkspaceNotConfigured


class BadRequest(Exception):
    """请求正文不合法。"""


def json_response(payload: dict, status: int = 200) -> JsonResponse:
    response = JsonResponse(payload, status=status, json_dumps_params={"ensure_ascii": False})
    response["Cache-Control"] = "no-store"
    return response


def error_response(
    code: str, detail: str, status: int, errors: list[str] | None = None
) -> JsonResponse:
    payload: dict = {"code": code, "detail": detail}
    if errors:
        payload["errors"] = errors
    return json_response(payload, status=status)


def read_payload(request) -> dict:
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


def protected(view=None, *, include_requested_scope: bool = True):
    """受保护入口装饰器。

    先校验服务端会话，再按账号的工作区成员关系解析作用域。作用域解析结果
    挂在 request.platform_scope 上，供视图直接使用。
    """

    def decorate(protected_view):
        @wraps(protected_view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return error_response(
                    "authentication_required", "请先登录后再访问受保护入口。", 401
                )
            try:
                requested_codes = (
                    services.requested_workspace_codes(request, kwargs.get("workspace_code"))
                    if include_requested_scope else []
                )
                scope = services.session_scope(request, requested_codes=requested_codes)
            except services.WorkspaceScopeDenied as exc:
                services.log_scope_denial(request, str(exc))
                return error_response(services.WORKSPACE_SCOPE_DENIED_CODE, str(exc), 403)
            except services.AccountNotProvisioned as exc:
                return error_response("account_not_provisioned", str(exc), 403)
            except WorkspaceNotConfigured as exc:
                return error_response("workspace_not_configured", exc.message, 403)
            request.platform_scope = scope
            return protected_view(request, *args, **kwargs)

        return wrapper

    return decorate(view) if view is not None else decorate
