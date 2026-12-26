"""规则版本只追加。候选依据与原导入行分开保存，确认采纳后才产生后继行。"""
from django.conf import settings
from django.db import models

from accounts.models import WorkspaceMembership
from imports.models import Entry
from workspaces.models import Shop


class SourceRule(models.Model):
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT)
    field = models.CharField(max_length=40)
    source = models.CharField(max_length=128)
    version = models.PositiveIntegerField()
    actor = models.CharField(max_length=150)
    time = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["shop", "field", "version"], name="unique_source_rule_version")
        ]


class Conflict(models.Model):
    entry = models.ForeignKey(Entry, on_delete=models.PROTECT)
    field = models.CharField(max_length=40)
    source = models.CharField(max_length=128)
    file_id = models.CharField(max_length=64)
    line = models.PositiveIntegerField()
    raw = models.JSONField()
    values = models.JSONField()
    observed_at = models.DateTimeField()
    rule = models.ForeignKey(SourceRule, null=True, on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    actor = models.CharField(max_length=150)
    time = models.DateTimeField(auto_now_add=True)
    state = models.CharField(max_length=16, default="pending")
    reason = models.TextField(blank=True)
    decided_by = models.CharField(max_length=150, blank=True)
    decided_at = models.DateTimeField(null=True)
    decided_version = models.PositiveIntegerField(null=True)
    successor = models.OneToOneField(
        Entry, null=True, related_name="approved_conflict", on_delete=models.PROTECT
    )


class Scan(models.Model):
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT)
    period = models.CharField(max_length=7)
    member = models.ForeignKey(WorkspaceMembership, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    scheduled_at = models.DateTimeField()
    version = models.PositiveIntegerField()
    state = models.CharField(max_length=16, default="queued")
    issues = models.JSONField(default=list)
    time = models.DateTimeField(auto_now_add=True)
