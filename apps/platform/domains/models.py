from django.db import models

from accounts.models import WorkspaceMembership
from workspaces.models import Shop


class Assignment(models.Model):
    """独立的业务岗位。成员改权后必须重新确认，配置事件只追加。"""
    member = models.ForeignKey(WorkspaceMembership, on_delete=models.PROTECT)
    member_revision = models.PositiveIntegerField()
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    actor = models.CharField(max_length=150)
    time = models.DateTimeField(auto_now_add=True)
    roles = models.JSONField(default=list)
    warehouses = models.JSONField(default=list)
    reason = models.TextField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["member", "shop", "revision"], name="duty_version")]


class Book(models.Model):
    """每个业务域使用独立表，按店铺串行提交当前版本。"""
    shop = models.OneToOneField(Shop, on_delete=models.PROTECT, related_name="+")
    revision = models.PositiveIntegerField(default=0)
    state = models.JSONField(default=dict)

    class Meta:
        abstract = True


class Operation(models.Model):
    domain = models.CharField(max_length=32)
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    member = models.ForeignKey(WorkspaceMembership, on_delete=models.PROTECT)
    actor = models.CharField(max_length=150)
    username = models.CharField(max_length=150)
    time = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=64)
    key = models.CharField(max_length=80)
    digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["domain", "shop", "revision"], name="operation_version"),
            models.UniqueConstraint(fields=["domain", "shop", "key"], name="operation_key"),
        ]
