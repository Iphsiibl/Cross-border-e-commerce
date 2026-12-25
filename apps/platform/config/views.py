"""单页应用入口视图。"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.csrf import ensure_csrf_cookie

_NOT_BUILT_HTML = (
    "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
    "<title>平台前端未构建</title></head><body>"
    "<p>前端资源未构建，请在 apps/platform/web 执行 npm install 与 npm run build。</p>"
    "</body></html>"
)


@ensure_csrf_cookie
def spa_index(request):
    """返回前端入口页，并下发 CSRF cookie 供同源前端提交 POST。"""
    index = settings.SPA_INDEX_PATH
    if not index.is_file():
        return HttpResponse(_NOT_BUILT_HTML, status=503, content_type="text/html; charset=utf-8")
    return HttpResponse(index.read_bytes(), content_type="text/html; charset=utf-8")
