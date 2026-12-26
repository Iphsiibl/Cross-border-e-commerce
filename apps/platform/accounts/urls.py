"""平台接口路由。"""

from __future__ import annotations

from django.urls import path

from accounts import demo, views

urlpatterns = [
    path("demo/identities", demo.choices),
    path("demo/identity", demo.switch),
    path("health", views.health, name="api-health"),
    path("setup/status", views.setup_status, name="api-setup-status"),
    path("setup", views.setup, name="api-setup"),
    path("auth/login", views.login, name="api-login"),
    path("auth/logout", views.logout, name="api-logout"),
    path("auth/third-party", views.third_party_status, name="api-third-party"),
    path("auth/switch-identity", views.switch_identity, name="api-switch-identity"),
    path("session", views.current_session, name="api-session"),
    path("grant-options", views.grant_options),
    path("accounts/<username>", views.account_detail),
    path("accounts/<username>/grants", views.update_account, {"action": "change"}),
    path("accounts/<username>/disable", views.update_account, {"action": "disable"}),
    path("accounts/<username>/audit", views.account_audit),
    path("accounts", views.account_collection, name="api-accounts"),
]
