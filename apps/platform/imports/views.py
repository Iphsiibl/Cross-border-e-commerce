"""批次导入的同源 HTTP 边界。每次请求按会话角色和工作台当前店铺重新授权。"""
from functools import wraps

from django.core.exceptions import RequestDataTooBig
from django.db import DatabaseError
from django.http import HttpResponse
from django.views.decorators.http import require_GET, require_POST

from accounts.http import BadRequest, error_response, json_response, protected, read_payload
from accounts.models import AccountProfile
from imports.exports import records_csv
from imports.files import FIELDS, FileError
from imports.samples import sample_file, template_csv
from workbench.services import ScopeDenied, require_shop
from workspaces.models import Workspace

_FILTERS = {"shop", "version", "source", "sku", "date", "order_no", "status", "kind", "period", "batch_id"}
_UPLOAD = {"shop", "source", "kind", "period", "fmt", "filename", "content", "sheet", "mapping", "units"}
_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "json": "application/json",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def endpoint(keys: set[str], *, browse: bool = False):
    def decorate(view):
        @protected
        def authorized(request):
            roles = request.platform_scope.membership.roles
            if AccountProfile.Role.FINANCE not in roles and not (browse and AccountProfile.Role.VIEWER in roles):
                raise ScopeDenied
            writing = request.method == "POST"
            data = read_payload(request) if writing else request.GET.dict()
            require_shop(request, data.get("shop"))
            repeated = any(len(values) != 1 for _, values in request.GET.lists())
            if (writing and request.GET) or set(data) - keys or repeated:
                raise BadRequest("参数未知或重复，请重新核对。")
            return view(request, data)

        @wraps(view)
        def wrapper(request):
            try:
                return authorized(request)
            except ScopeDenied:
                return error_response("scope_denied", "当前身份或店铺无权操作。", 403)
            except (BadRequest, FileError) as exc:
                return error_response("invalid_input", str(exc), 400)
            except RequestDataTooBig:
                return error_response("upload_too_large", "文件超过上传限制，请分批导入。", 400)
            except DatabaseError:
                return error_response("import_unavailable", "批次或审计暂不可用，请稍后重试。", 503)
        return wrapper
    return decorate


def _download(data: bytes, name: str, fmt: str):
    response = HttpResponse(data, content_type=_TYPES[fmt])
    response["Content-Disposition"] = f'attachment; filename="{name}.{fmt}"'
    response["Cache-Control"] = "no-store"
    return response


@require_GET
@endpoint({"shop", "kind"})
def template(request, data):
    kind = data.get("kind")
    return _download(template_csv(kind), f"template-{kind}", "csv")


@require_GET
@endpoint({"shop", "kind", "fmt"})
def sample(request, data):
    workspace = request.platform_scope.workspace
    if (workspace.kind, workspace.code, data["shop"]) != (Workspace.Kind.DEMO, "DEMO", "US-01"):
        raise ScopeDenied
    kind, fmt = data.get("kind"), data.get("fmt")
    return _download(sample_file(kind, fmt), f"DEMO-US-01-A-{kind}", fmt)


def with_ledger(view):
    @wraps(view)
    def wrapper(request, data):
        from imports import ledger

        try:
            return view(request, data, ledger)
        except ledger.ImportFailure as exc:
            return error_response(exc.code, exc.detail, exc.status)
    return wrapper


@require_GET
@endpoint(_FILTERS, browse=True)
@with_ledger
def history(request, data, ledger):
    result = ledger.history(request, data)
    return json_response({**result, "fields": FIELDS})


@require_GET
@endpoint(_FILTERS)
@with_ledger
def export(request, data, ledger):
    result = ledger.history(request, data)
    return _download(records_csv(result["items"]), "records", "csv")


@require_POST
@endpoint(_UPLOAD)
@with_ledger
def preview(request, data, ledger):
    return json_response(ledger.propose(request, data))


@require_POST
@endpoint(_UPLOAD | {"token", "links", "reason"})
@with_ledger
def confirm(request, data, ledger):
    result, status = ledger.commit(request, data)
    return json_response(result, status)


_PERIOD = {"shop", "period"}


@require_GET
@endpoint(_PERIOD, browse=True)
@with_ledger
def quality(request, data, ledger):
    from imports.quality import services
    return json_response(services.overview(request, data))


def _change(operation, keys):
    @require_POST
    @endpoint(keys)
    @with_ledger
    def change(request, data, ledger):
        from imports.quality import services
        if set(data) != keys and operation != "review":
            raise ledger._invalid()
        getattr(services, operation)(request, data)
        return json_response({"ok": True})
    return change


quality_rule = _change("rule", _PERIOD | {"field", "source", "version"})
quality_review = _change("review", _UPLOAD | {"token", "line"})
quality_resolve = _change("resolve", _PERIOD | {"id", "decision", "reason"})
quality_schedule = _change("schedule", _PERIOD | {"scheduled_at"})
