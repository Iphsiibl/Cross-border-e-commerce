"""工作区范围内的接口路由。"""

from __future__ import annotations

from django.urls import path

from workspaces import views

urlpatterns = [
    path("workspaces", views.workspace_collection, name="api-workspaces"),
    path("workspaces/<workspace_code>", views.workspace_detail, name="api-workspace-detail"),
    path(
        "workspaces/<workspace_code>/shops",
        views.shop_list,
        name="api-workspace-shops",
    ),
    path("shops", views.shop_list, name="api-shops"),
    path("shops/<code>", views.shop_detail, name="api-shop-detail"),
    path("warehouses/<shop_code>/<code>", views.warehouse_list),
    path("warehouses", views.warehouse_list, name="api-warehouses"),
    path("summary", views.summary, name="api-summary"),
]
