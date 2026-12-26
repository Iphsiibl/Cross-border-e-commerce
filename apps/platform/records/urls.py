from django.urls import path

from records import views

urlpatterns = [
    path("records", views.collection),
    path("records/preview", views.preview),
    path("records/<int:pk>", views.detail),
    path("records/<int:pk>/revise", views.revise),
]
