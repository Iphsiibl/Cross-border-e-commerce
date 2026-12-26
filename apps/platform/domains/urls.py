from django.urls import path

from . import views

urlpatterns = [
    path("duties", views.duties),
    path("domain-options", views.links),
    path("domain-notices", views.notices),
    path("domains/<slug:domain>", views.business),
    path("domains/<slug:domain>/export", views.download),
]
