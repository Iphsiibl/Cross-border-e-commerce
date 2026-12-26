"""授权审计只接受服务端生成的字段与原因码。"""
from django.db import models


class AuthorizationEvent(models.Model):
    workspace = models.ForeignKey("workspaces.Workspace", on_delete=models.PROTECT)
    actor = models.CharField(max_length=150)
    time = models.DateTimeField(auto_now_add=True)
    object_id = models.CharField(max_length=150, db_index=True)
    action = models.CharField(max_length=24)
    version = models.CharField(max_length=12, default="不适用")
    success = models.BooleanField()
    reason = models.CharField(max_length=64)

    class Meta:
        ordering = ["id"]
