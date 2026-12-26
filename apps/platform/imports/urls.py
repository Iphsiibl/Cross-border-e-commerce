from django.urls import path

from imports import views

urlpatterns = [
    path("imports", views.history),
    path("imports/template", views.template),
    path("imports/sample", views.sample),
    path("imports/preview", views.preview),
    path("imports/confirm", views.confirm),
    path("imports/export", views.export),
]
