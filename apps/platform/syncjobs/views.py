"""同步任务仅接受服务端会话授权。任务归属、检查点和版本由内核复验。"""
from datetime import date, datetime
from functools import wraps
import json

from django.core.exceptions import RequestDataTooBig
from django.db import DatabaseError
from django.views.decorators.http import require_http_methods, require_POST

from accounts import grants
from accounts.http import BadRequest, error_response, json_response, protected
from syncjobs.source import REPLAY_SCOPE, SCENARIOS
from workbench.services import ScopeDenied
from workspaces.models import Workspace

_REQUIRED = {"source", "shop", "warehouse", "start", "end"}
_IDENTITY = {"role", "roles", "actor", "username", "user", "user_id", "member_id",
             "workspace", "workspace_code", "workspace_id"}


def _object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise BadRequest("参数重复。")
    return values


def _data(request):
    if request.method == "GET":
        if request.body:
            raise BadRequest("查询不接受请求正文。")
        return {}
    data = json.loads(request.body.decode("utf-8") or "{}", object_pairs_hook=_object)
    if not isinstance(data, dict):
        raise BadRequest("请提交 JSON 对象。")
    return data


def _validate(scope, data, *, create=False):
    required = _REQUIRED | ({"token"} if create else set())
    if (not required <= data.keys() or data.keys() - required - {"scenario", "scheduled_at"}
            or not all(isinstance(v, str) and v.isprintable() for v in data.values())
            or any(not data[key].strip() for key in required)):
        raise BadRequest("请核对来源、店仓、日期和预览凭证。")
    source, scenario = data["source"], data.get("scenario", "normal")
    if source not in ("replay", "erp") or scenario not in SCENARIOS or (source == "erp" and scenario != "normal"):
        raise BadRequest("请选择有效来源和场景。")
    start, end = date.fromisoformat(data["start"]), date.fromisoformat(data["end"])
    if start.isoformat() != data["start"] or end.isoformat() != data["end"] or end < start:
        raise BadRequest("请核对日期范围。")
    if data.get("scheduled_at") and datetime.fromisoformat(data["scheduled_at"]).tzinfo is None:
        raise BadRequest("定时执行时间须包含时区。")
    pair = data["shop"], data["warehouse"]
    if source == "replay":
        if (scope.workspace.kind != Workspace.Kind.DEMO or scope.workspace.code != "DEMO"
                or not scope.membership.initial_admin or pair != REPLAY_SCOPE):
            raise ScopeDenied
    elif scope.workspace.kind != Workspace.Kind.BUSINESS or not grants.visible_warehouses(scope).filter(
            shop__code=pair[0], warehouse__code=pair[1]).exists():
        raise ScopeDenied


def endpoint(view):
    @protected
    def authorized(request, **kwargs):
        if not grants.is_manager(request.platform_scope):
            raise ScopeDenied
        data = _data(request)
        if _IDENTITY.intersection(data) or _IDENTITY.intersection(request.GET):
            raise ScopeDenied
        if request.GET:
            raise BadRequest("同步入口不接受查询参数。")
        from syncjobs import engine
        try:
            return view(request, data, engine, **kwargs)
        except engine.JobError as exc:
            return error_response(exc.code, exc.detail, exc.status)

    @wraps(view)
    def wrapper(request, **kwargs):
        try:
            return authorized(request, **kwargs)
        except ScopeDenied:
            return error_response("scope_denied", "当前身份或店仓无权执行此操作。", 403)
        except BadRequest as exc:
            return error_response("invalid_input", str(exc), 400)
        except (ValueError, RecursionError, RequestDataTooBig):
            return error_response("invalid_input", "请检查 JSON、日期和执行时间。", 400)
        except DatabaseError:
            return error_response("sync_unavailable", "同步任务或审计暂不可用，请稍后重试。", 503)
    return wrapper


@require_http_methods(["GET", "POST"])
@endpoint
def jobs(request, data, engine):
    if request.method == "GET":
        return json_response(engine.overview(request))
    _validate(request.platform_scope, data, create=True)
    return json_response(engine.create(request, data), 201)


@require_POST
@endpoint
def preview(request, data, engine):
    _validate(request.platform_scope, data)
    return json_response(engine.preview(request, data))


@require_POST
@endpoint
def control(request, data, engine, pk, action):
    if data or not 0 < pk < 2**63 or action not in ("pause", "cancel", "resume", "retry"):
        raise BadRequest("请核对任务编号和操作。")
    return json_response(engine.control(request, pk, action))
