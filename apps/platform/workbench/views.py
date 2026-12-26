"""工作台 HTTP 入口。"""
from functools import wraps

from django.db import DatabaseError
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.http import BadRequest, error_response, json_response, protected, read_payload
from workbench import services


def in_scope(view):
    @protected
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except services.ScopeDenied:
            return error_response("scope_denied", "当前范围无权访问，请重新选择店铺。", 403)
        except DatabaseError:
            return error_response("workbench_unavailable", "工作台暂不可用，请刷新后重试。", 503)
        except BadRequest as exc:
            return error_response("invalid_input", str(exc), 400)
    return wrapper


def _board(request):
    scope = request.platform_scope
    shop = services.selected_shop(request)
    recent, incomplete = services.record_lists(scope, shop)
    notices = services.visible_notifications(scope, shop)
    return json_response({
        "shop": shop.code if shop else None,
        "shops": list(services.authorized_shops(scope).values("code", "display_name")),
        "recent": recent,
        "incomplete": incomplete,
        "failures": services.failures(scope, shop),
        "notifications": [services.notice_payload(n) for n in notices],
    })


@require_GET
@in_scope
def board(request):
    return _board(request)


@require_POST
@in_scope
def switch_scope(request):
    services.select_shop(request, read_payload(request).get("shop"))
    return _board(request)


def _notification(request, pk, *, mark_read):
    shop = services.selected_shop(request)
    notices = services.visible_notifications(request.platform_scope, shop).filter(pk=pk)
    if mark_read:
        notices.filter(read_at__isnull=True).update(read_at=timezone.now())
    notice = notices.first()
    if not notice:
        raise services.ScopeDenied
    return json_response(services.notice_payload(notice))


@require_GET
@in_scope
def detail(request, pk):
    return _notification(request, pk, mark_read=False)


@require_POST
@in_scope
def mark_read(request, pk):
    return _notification(request, pk, mark_read=True)
