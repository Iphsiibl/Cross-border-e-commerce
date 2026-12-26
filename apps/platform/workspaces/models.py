"""工作区与店铺。

口径说明：
- 工作区独立保留：演示区与业务区不混用。同一类型只保留一个工作区，
  第二个工作区建立后不覆盖原记录（Q-230）。
- 业务工作区不设默认编号、显示名、站点、时区、币种与来源标注，一律取本机
  显式配置或管理员显式提供的值（Q-231）。
"""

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
    site = models.CharField(max_length=16, blank=True, default="", verbose_name="站点")
    timezone = models.CharField(max_length=64, blank=True, default="", verbose_name="时区")
    currency = models.CharField(max_length=8, blank=True, default="", verbose_name="币种")
    # 管理员手填业务配置或创建第二个工作区时保存来源。首次使用部署配置时动态解析。
    source_label = models.CharField(max_length=64, blank=True, default="", verbose_name="来源标注")
    is_active = models.BooleanField(default=True, verbose_name="是否有效")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "工作区"
        verbose_name_plural = "工作区"
        ordering = ["code"]
        constraints = [
            # 同一类型只保留一个工作区：演示区独立保留，第二个工作区是业务区。
            models.UniqueConstraint(fields=["kind"], name="uniq_workspace_kind")
        ]

    @property
    def kind_label(self) -> str:
        return dict(self.Kind.choices).get(self.kind, self.kind)

    @property
    def resolved_source_label(self) -> str | None:
        """来源标注。

        优先取管理员创建时固化的来源。依赖部署配置的工作区在配置被移除后无法解析身份。
        """
        if self.source_label:
            return self.source_label
        template = settings.PLATFORM_WORKSPACE_TEMPLATES.get(self.kind)
        return template.get("source_label") if template else None

    def to_payload(self) -> dict:
        return {
            "code": self.code,
            "display_name": self.display_name,
            "kind": self.kind,
            "kind_label": self.kind_label,
            "site": self.site,
            "timezone": self.timezone,
            "currency": self.currency,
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


class Warehouse(models.Model):
    """仓库编号在工作区内唯一，明细按店仓组合授权。"""

    workspace = models.ForeignKey(
        Workspace, related_name="warehouses", on_delete=models.CASCADE, verbose_name="工作区"
    )
    code = models.CharField(max_length=32, verbose_name="稳定编号")
    display_name = models.CharField(max_length=64, verbose_name="显示名")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "仓库"
        verbose_name_plural = "仓库"
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "code"], name="uniq_warehouse_code_per_workspace"
            )
        ]

    def to_payload(self) -> dict:
        return {"code": self.code, "display_name": self.display_name}
