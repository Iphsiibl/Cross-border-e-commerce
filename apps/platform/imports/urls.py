from django.urls import path

from imports import views

urlpatterns = [
    path("imports", views.history),
    path("imports/template", views.template),
    path("imports/sample", views.sample),
    path("imports/preview", views.preview),
    path("imports/confirm", views.confirm),
    path("imports/export", views.export),
    path("imports/quality", views.quality),
    path("imports/quality/rule", views.quality_rule),
    path("imports/quality/review", views.quality_review),
    path("imports/quality/resolve", views.quality_resolve),
    path("imports/quality/schedule", views.quality_schedule),
]
