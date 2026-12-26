from django.urls import path

from syncjobs import views

urlpatterns = [
    path("sync/jobs", views.jobs),
    path("sync/preview", views.preview),
    path("sync/jobs/<int:pk>/<str:action>", views.control),
]
