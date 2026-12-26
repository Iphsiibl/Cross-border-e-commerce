"""本机维护只接受备份标识和确认信息，不接受文件路径或局部恢复范围。"""
import re
from functools import wraps

from django.db import DatabaseError
from django.views.decorators.http import require_GET, require_POST

from accounts.http import BadRequest, error_response, json_response, protected, read_payload
from accounts.services import actions_for
from config.views import spa_index
from maintenance import services


def restricted(action):
    def decorate(view):
        @protected
        @wraps(view)
        def authorized(request):
            scope = request.platform_scope
            if (scope.identity.workspace["code"] != scope.workspace.code
                    or action not in actions_for(scope.membership.roles)):
                raise services.Failure("maintenance_denied", "需要本机管理员权限。", 403)
            return view(request)

        @wraps(view)
        def wrapper(request):
            try:
                # FR-092 的维护页面和接口统一用 403，其他模块仍使用既有 401 契约。
                if not request.user.is_authenticated:
                    return error_response("maintenance_denied", "请使用本机管理员账号登录。", 403)
                return authorized(request)
            except BadRequest as exc:
                return error_response("invalid_input", str(exc), 400)
            except services.Failure as exc:
                return error_response(exc.code, str(exc), exc.status)
            except (DatabaseError, OSError):
                return error_response("maintenance_unavailable", "本机维护暂不可用，请检查存储与审计。", 503)
        return wrapper
    return decorate


def arguments(request, fields):
    data = read_payload(request)
    if data.keys() - set(fields):
        raise BadRequest("仅支持本机实例的完整备份与恢复，请核对参数。")
    if "id" in fields:
        value = data.get("id")
        if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
            raise BadRequest("请指定有效的备份编号。")
    return data


@require_GET
@restricted("maintain")
def page(request):
    response = spa_index(request)
    response["Cache-Control"] = "no-store"
    return response


@require_GET
@restricted("maintain")
def overview(request):
    return json_response(services.overview())


@require_POST
@restricted("backup")
def backup(request):
    arguments(request, ())
    return json_response(services.create_backup("manual", request.platform_scope.identity.actor), 201)


@require_POST
@restricted("backup")
def verify(request):
    data = arguments(request, ("id",))
    return json_response(services.inspect_backup(request, data["id"]))


@require_POST
@restricted("restore")
def preview(request):
    data = arguments(request, ("id",))
    return json_response(services.inspect_backup(request, data["id"], preview=True))


@require_POST
@restricted("restore")
def restore(request):
    data = arguments(request, ("id", "token", "confirm"))
    return json_response(services.restore(request, data["id"], data.get("token"), data.get("confirm")))
