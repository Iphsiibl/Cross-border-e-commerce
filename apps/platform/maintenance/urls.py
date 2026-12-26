from django.urls import path

from maintenance import views

urlpatterns = [
    path("maintenance", views.page),
    path("maintenance/", views.page),
    path("api/maintenance", views.overview),
    path("api/maintenance/backup", views.backup),
    path("api/maintenance/verify", views.verify),
    path("api/maintenance/preview", views.preview),
    path("api/maintenance/restore", views.restore),
]
