"""账期结果只追加。业务上的锁期与复核状态单独记录。"""
from django.db import models

from accounts.models import WorkspaceMembership
from workspaces.models import Shop


class Snapshot(models.Model):
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT)
    member = models.ForeignKey(WorkspaceMembership, on_delete=models.PROTECT)
    actor = models.CharField(max_length=150)
    period = models.CharField(max_length=7)
    version = models.PositiveIntegerField()
    cutoff = models.DateTimeField()
    site = models.CharField(max_length=128)
    timezone = models.CharField(max_length=128)
    currency = models.CharField(max_length=3)
    rule_version = models.CharField(max_length=64)
    time = models.DateTimeField(auto_now_add=True)
    rows = models.JSONField(default=list)
    issues = models.JSONField(default=list)
    profit = models.JSONField(default=dict)
    settlement = models.JSONField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "period", "version", "cutoff", "currency", "timezone", "site", "rule_version"],
                name="unique_period_calculation",
            )
        ]
