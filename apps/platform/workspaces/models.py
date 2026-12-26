"""工作区与店铺。"""

from __future__ import annotations

from django.conf import settings
from django.db import models


class Workspace(models.Model):
    """本机工作区。演示区独立保留，不与业务区混用。"""

    class Kind(models.TextChoices):
        DEMO = "demo", "演示"
        BUSINESS = "business", "业务"

    code = models.CharField(max_length=32, unique=True, verbose_name="稳定编号")
    display_name = models.CharField(max_length=64, verbose_name="显示名")
    kind = models.CharField(max_length=16, choices=Kind.choices, verbose_name="演示或业务标记")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "工作区"
        verbose_name_plural = "工作区"
        ordering = ["code"]

    @property
    def kind_label(self) -> str:
        return dict(self.Kind.choices).get(self.kind, self.kind)

    @property
    def source_label(self) -> str | None:
        """数据来源标签。演示区标「演示」。"""
        template = settings.PLATFORM_WORKSPACE_TEMPLATES.get(self.kind)
        return template.get("source_label") if template else None

    def to_payload(self) -> dict:
        return {
            "code": self.code,
            "display_name": self.display_name,
            "kind": self.kind,
            "kind_label": self.kind_label,
        }


class Shop(models.Model):
    """店铺。站点、时区与币种取本机显式配置，不按浏览器语言推断。"""

    workspace = models.ForeignKey(
        Workspace, related_name="shops", on_delete=models.CASCADE, verbose_name="工作区"
    )
    code = models.CharField(max_length=32, verbose_name="稳定编号")
    display_name = models.CharField(max_length=64, verbose_name="显示名")
    site = models.CharField(max_length=16, verbose_name="站点")
    timezone = models.CharField(max_length=64, verbose_name="时区")
    currency = models.CharField(max_length=8, verbose_name="币种")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "店铺"
        verbose_name_plural = "店铺"
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "code"], name="uniq_shop_code_per_workspace"
            )
        ]

    def to_payload(self) -> dict:
        return {
            "code": self.code,
            "display_name": self.display_name,
            "site": self.site,
            "timezone": self.timezone,
            "currency": self.currency,
        }
