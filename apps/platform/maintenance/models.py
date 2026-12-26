"""独立维护审计，恢复旧快照时不回滚本机维护操作本身。"""
from django.db import models


class MaintenanceEvent(models.Model):
    # 恢复可能替换账号、工作区和业务对象。只保存执行时的标识，不挂业务外键。
    actor = models.CharField(max_length=150)
    time = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=16)
    backup_id = models.CharField(max_length=32, blank=True)
    previous_id = models.CharField(max_length=32, blank=True)
    success = models.BooleanField()
    reason = models.CharField(max_length=256)
    version = models.CharField(max_length=128)
    item = models.JSONField(default=dict)

    class Meta:
        ordering = ["-time", "-pk"]
