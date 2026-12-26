"""本地站内通知。每个来源事件对同一收件人只生成一条。"""
from django.db import models

from accounts.models import WorkspaceMembership
from workspaces.models import Shop


class Notification(models.Model):
    class Kind(models.TextChoices):
        SAVED = "saved", "复算记录已保存"
        REVISED = "revised", "复算记录已修订"
        COMPLETED = "completed", "复算缺项已补齐"
        BACKUP_FAILED = "backup_failed", "本机备份失败"
        TRACE_DEGRADED = "trace_degraded", "追踪服务已降级"
        SYNC_COMPLETED = "sync_completed", "订单同步已完成"

    member = models.ForeignKey(WorkspaceMembership, on_delete=models.CASCADE)
    shop = models.ForeignKey(Shop, null=True, on_delete=models.CASCADE)
    event_key = models.CharField(max_length=160)
    kind = models.CharField(max_length=24, choices=Kind.choices)
    record_id = models.CharField(max_length=128, blank=True)
    time = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-time", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["member", "event_key"], name="unique_notification_event")
        ]


class ScopeEvent(models.Model):
    """仅记录可见店铺。被拒绝的目标原文不落库。"""

    actor = models.CharField(max_length=150)
    member = models.ForeignKey(WorkspaceMembership, on_delete=models.PROTECT)
    shop = models.ForeignKey(Shop, null=True, on_delete=models.PROTECT)
    time = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=24, default="switch_shop")
    version = models.CharField(max_length=12, default="不适用")
    success = models.BooleanField()
    reason = models.CharField(max_length=64)
