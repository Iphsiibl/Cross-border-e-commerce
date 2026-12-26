from django.urls import path, re_path

from observability import jaeger, model_control, operations, summary

urlpatterns = [
    path("operations", operations.page),
    path("operations/", operations.page),
    path("api/operations", operations.overview),
    path("api/operations/summary", summary.summary),
    path("api/operations/model", model_control.control),
    re_path(r"^operations/jaeger(?:/(?P<resource>.*))?$", jaeger.proxy),
]
