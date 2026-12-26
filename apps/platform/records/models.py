"""手录复算版本与本机审计。一个版本只允许一个直接后继。"""
from django.db import models

from accounts.models import WorkspaceMembership
from workspaces.models import Shop


class Record(models.Model):
    class Status(models.TextChoices):
        SAVED = "已保存"
        INCOMPLETE = "待补"

    shop = models.ForeignKey(Shop, on_delete=models.PROTECT)
    source = models.CharField(max_length=64)
    source_id = models.CharField(max_length=128)
    order_id = models.CharField(max_length=128)
    sku = models.CharField(max_length=128)
    as_of = models.DateField()
    inputs = models.JSONField()
    result = models.JSONField()
    status = models.CharField(max_length=8, choices=Status.choices)
    time = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField()
    previous = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, related_name="successor"
    )

    class Meta:
        ordering = ["-time", "-pk"]
        constraints = [
            # 店铺 FK 已带工作区，此表只收手录复算对象；订单号不是去重键。
            models.UniqueConstraint(
                fields=["shop", "source", "source_id", "version"], name="unique_manual_version"
            ),
        ]


class RecordEvent(models.Model):
    """仅记录受控字段；拒绝时不引用不存在的记录或未授权对象。"""
    member = models.ForeignKey(WorkspaceMembership, on_delete=models.PROTECT)
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT)
    actor = models.CharField(max_length=150)
    username = models.CharField(max_length=150)
    source = models.CharField(max_length=64)
    action = models.CharField(max_length=16)
    record = models.OneToOneField(Record, null=True, on_delete=models.PROTECT, related_name="event")
    # 未成功修订时只记录已授权的原版，不引用回滚的版本号。
    target_id = models.PositiveBigIntegerField(null=True)
    version = models.PositiveIntegerField(null=True)
    time = models.DateTimeField(auto_now_add=True)
    success = models.BooleanField()
    reason = models.CharField(max_length=64)
