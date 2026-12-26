"""根路由：API 与同源单页应用。"""

from __future__ import annotations

from django.urls import include, path, re_path

from config import views

urlpatterns = [
    path("", include("observability.urls")),
    path("", include("maintenance.urls")),
    path("api/", include("accounts.urls")),
    path("api/", include("workspaces.urls")),
    path("api/", include("workbench.urls")),
    path("api/", include("records.urls")),
    path("api/", include("imports.urls")),
    path("api/", include("syncjobs.urls")),
    path("api/", include("periods.urls")),
    path("api/", include("domains.urls")),
    # 单页应用前端路由：除 /api/ 与 /static/ 外都返回前端入口。
    re_path(r"^(?!api/|static/)[^.]*$", views.spa_index, name="spa-index"),
]
