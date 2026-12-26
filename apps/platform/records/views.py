"""单笔利润桥 HTTP 入口，所有读写均要求绑定当前授权店铺。"""
from functools import wraps

from django.db import DatabaseError
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from accounts.http import BadRequest, error_response, json_response, protected, read_payload
from records import queries, services
from workbench.services import ScopeDenied, require_shop


def endpoint(view):
    @protected
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except ScopeDenied:
            return error_response("scope_denied", "当前范围无权访问该记录。", 403)
        except BadRequest as exc:
            return error_response("invalid_input", str(exc), 400)
        except services.Rejected as exc:
            body = {"code": exc.code, "detail": str(exc)}
            if exc.reload_id is not None:
                body["reload_id"] = exc.reload_id
            return json_response(body, exc.status)
        except DatabaseError:
            return error_response("record_unavailable", "记录或审计暂不可用，请刷新后重试。", 503)
    return wrapper


@require_POST
@endpoint
def preview(request):
    body, status = services.run(request, read_payload(request), save=False)
    return json_response(body, status)


def _save(request, previous_id=None):
    row, status = services.run(request, read_payload(request), save=True, previous_id=previous_id)
    return json_response(queries.payload(row), status)


@require_POST
@endpoint
def revise(request, pk):
    return _save(request, pk)


@require_http_methods(["GET", "POST"])
@endpoint
def collection(request):
    if request.method == "POST":
        return _save(request)
    shop = require_shop(request, request.GET.get("shop"))
    rows = queries.history(request.platform_scope, shop, request.GET)
    items = [queries.payload(row) for row in rows]
    return json_response({"items": items, "total": len(items)})


@require_GET
@endpoint
def detail(request, pk):
    shop = require_shop(request, request.GET.get("shop"))
    row = queries.history(request.platform_scope, shop, {}).filter(pk=pk).first()
    if not row:
        raise ScopeDenied
    return json_response(queries.payload(row))
