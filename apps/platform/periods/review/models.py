"""同一快照的操作按修订号追加，不改写先前确认的数据。"""
from django.db import models

from accounts.models import WorkspaceMembership
from periods.models import Snapshot


class ReviewEvent(models.Model):
    snapshot = models.ForeignKey(Snapshot, on_delete=models.PROTECT, related_name="review_events")
    revision = models.PositiveIntegerField()
    member = models.ForeignKey(WorkspaceMembership, on_delete=models.PROTECT)
    actor = models.CharField(max_length=150)
    time = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=16)
    ref = models.PositiveBigIntegerField(null=True)
    # 锁期事件关联上一锁期版，复核与关闭事件关联核平后的更正版。
    target = models.ForeignKey(Snapshot, null=True, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(blank=True)
    rule = models.TextField(blank=True)
    amount = models.TextField(blank=True)
    analysis = models.JSONField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["snapshot", "revision"], name="unique_period_revision"),
        ]
