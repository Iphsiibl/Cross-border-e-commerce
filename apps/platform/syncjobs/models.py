"""持久任务、脱敏订单覆盖记录与不可变操作事件。"""
from django.db import models

from accounts.models import WorkspaceMembership
from workspaces.models import Shop, Warehouse


class Job(models.Model):
    member = models.ForeignKey(WorkspaceMembership, on_delete=models.PROTECT)
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT)
    warehouse = models.ForeignKey(Warehouse, null=True, on_delete=models.PROTECT)
    source = models.CharField(max_length=12)
    scenario = models.CharField(max_length=16)
    start = models.DateField()
    end = models.DateField()
    state = models.CharField(max_length=16, default="queued")
    revision = models.PositiveIntegerField()
    version = models.PositiveIntegerField()
    processed = models.PositiveBigIntegerField(default=0)
    total = models.PositiveBigIntegerField()
    checkpoint = models.PositiveBigIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)
    reason = models.CharField(max_length=128, blank=True)
    trace_id = models.CharField(max_length=32, unique=True)
    scheduled_at = models.DateTimeField(null=True)
    available_at = models.DateTimeField()
    lease_until = models.DateTimeField(null=True)
    lease_id = models.CharField(max_length=32, blank=True)
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["state"], condition=models.Q(state="running"),
                                    name="one_running_order_sync")
        ]


class SyncOrder(models.Model):
    job = models.ForeignKey(Job, on_delete=models.PROTECT)
    order_key = models.CharField(max_length=64)
    category = models.CharField(max_length=16)
    day = models.DateField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["job", "order_key"], name="unique_sync_order")
        ]


class JobEvent(models.Model):
    job = models.ForeignKey(Job, on_delete=models.PROTECT)
    actor = models.CharField(max_length=150)
    action = models.CharField(max_length=16)
    state = models.CharField(max_length=16)
    checkpoint = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=128, blank=True)
    time = models.DateTimeField(auto_now_add=True)
