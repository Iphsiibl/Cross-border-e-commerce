from django.urls import path

from workbench import views

urlpatterns = [
    path("workbench", views.board),
    path("workbench/scope", views.switch_scope),
    path("workbench/notifications/<int:pk>", views.detail),
    path("workbench/notifications/<int:pk>/read", views.mark_read),
]
