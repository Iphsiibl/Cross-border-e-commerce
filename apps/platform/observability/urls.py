from django.urls import path, re_path

from observability import jaeger, operations

urlpatterns = [
    path("operations", operations.page),
    path("operations/", operations.page),
    path("api/operations", operations.overview),
    re_path(r"^operations/jaeger(?:/(?P<resource>.*))?$", jaeger.proxy),
]
