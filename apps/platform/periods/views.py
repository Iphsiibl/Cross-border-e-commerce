"""同源财务入口。用户输入限于所选范围和截点，金额及证据只取服务端记录。"""
from functools import wraps

from django.core.exceptions import RequestDataTooBig
from django.db import DatabaseError, transaction
from django.http import HttpResponse
from django.views.decorators.http import require_GET, require_http_methods

from accounts.http import BadRequest, error_response, json_response, protected, read_payload
from imports import ledger

from . import services


def endpoint(view):
    @protected
    @wraps(view)
    def authorized(request, **kwargs):
        try:
            if request.method == "POST":
                if request.GET:
                    raise ValueError
                data = read_payload(request)
            else:
                if request.body or any(len(values) != 1 for _, values in request.GET.lists()):
                    raise ValueError
                data = request.GET.dict()
            return ledger._service(view)(request, data, **kwargs)
        except ledger.ImportFailure as exc:
            if exc.code in ("invalid_import", "import_unavailable"):
                return error_response("period_error", "请核对账期范围、店铺配置及截点。" if exc.status == 400
                                      else "账期数据暂不可用，请稍后重试。", exc.status)
            return error_response(exc.code, exc.detail, exc.status)
        except (BadRequest, ValueError, RequestDataTooBig, RecursionError):
            return error_response("invalid_period", "请核对账期参数。", 400)
        except DatabaseError:
            return error_response("period_unavailable", "账期数据暂不可用。", 503)
    return authorized


@require_http_methods(["GET", "POST"])
@endpoint
def periods(request, data):
    if request.method == "GET":
        if set(data) != {"shop", "period"}:
            raise ValueError
        return json_response(services.listing(request, data))
    if set(data) != {"shop", "period", "currency", "timezone", "version", "cutoff"}:
        raise ValueError
    result, status = services.run(request, data)
    return json_response(result, status)


@require_GET
@endpoint
def detail(request, data, pk):
    if set(data) != {"shop"}:
        raise ValueError
    return json_response(services.payload(services.authorized_snapshot(request, data["shop"], pk)))


@require_http_methods(["GET", "POST"])
@endpoint
def review(request, data, pk):
    from .review import services as reviews

    if request.method == "POST":
        return json_response(reviews.change(request, pk, data))
    if set(data) != {"shop"}:
        raise ValueError
    return json_response(reviews.overview(request, data["shop"], pk))


@require_GET
@endpoint
def download(request, data, pk):
    from .exports import export
    from .review import services as reviews

    fmt = data.get("fmt")
    if set(data) != ({"shop", "fmt", "sheet"} if fmt == "csv" else {"shop", "fmt"}):
        raise ValueError
    with transaction.atomic():
        snapshot = services.authorized_snapshot(request, data["shop"], pk, writing=True)
        state = reviews.overview(request, data["shop"], pk, export=True)
        report = services.payload(snapshot)
    content = export(report, state, fmt=fmt, sheet=data.get("sheet"))
    mime = ("text/csv; charset=utf-8" if fmt == "csv"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    name = f"period-{pk}-r{state['revision']}" + ("-" + data["sheet"] if fmt == "csv" else "")
    response = HttpResponse(content, content_type=mime)
    response["Content-Disposition"] = f'attachment; filename="{name}.{fmt}"'
    response["Cache-Control"] = "private, no-store"
    return response
