"""一个店铺一条追加式版本链，明细更正只追加后继。"""
from django.db import models

from accounts.models import WorkspaceMembership
from records.models import Record
from workspaces.models import Shop


class Batch(models.Model):
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT)
    source = models.CharField(max_length=128)
    kind = models.CharField(max_length=16)
    period = models.CharField(max_length=7)
    version = models.PositiveIntegerField()
    file_id = models.CharField(max_length=64)
    template_version = models.CharField(max_length=32)
    site = models.CharField(max_length=16)
    timezone = models.CharField(max_length=64)
    observed_at = models.DateTimeField()
    actor = models.CharField(max_length=150)
    time = models.DateTimeField(auto_now_add=True)
    count = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["shop", "version"], name="unique_import_shop_version")
        ]


class Entry(models.Model):
    batch = models.ForeignKey(Batch, on_delete=models.PROTECT)
    line = models.PositiveIntegerField()
    record_id = models.TextField()
    raw = models.JSONField()
    values = models.JSONField()
    status = models.CharField(max_length=16)
    reason = models.TextField(blank=True)
    previous = models.OneToOneField(
        "self", null=True, related_name="successor", on_delete=models.PROTECT
    )
    manual = models.ForeignKey(Record, null=True, on_delete=models.PROTECT)
    linked = models.ForeignKey("self", null=True, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["batch", "line"], name="unique_import_line")
        ]


class ImportEvent(models.Model):
    batch = models.OneToOneField(Batch, related_name="event", on_delete=models.PROTECT)
    member = models.ForeignKey(WorkspaceMembership, on_delete=models.PROTECT)
    actor = models.CharField(max_length=150)
    action = models.CharField(max_length=16)
    version = models.PositiveIntegerField()
    time = models.DateTimeField(auto_now_add=True)
    success = models.BooleanField()
    reason = models.CharField(max_length=64)
