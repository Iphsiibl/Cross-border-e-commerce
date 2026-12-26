from django.urls import path

from . import views

urlpatterns = [
    path("periods", views.periods),
    path("periods/<int:pk>", views.detail),
    path("periods/<int:pk>/review", views.review),
    path("periods/<int:pk>/export", views.download),
]
