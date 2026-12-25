"""本机身份记录。身份来自服务端会话，角色与工作区不来自请求参数。"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from workspaces.models import Shop, Workspace


class AccountProfile(models.Model):
    """账号在本机平台中的身份：角色、工作区与默认店铺。"""

    class Role(models.TextChoices):
        ADMIN = "admin", "管理员"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="platform_profile",
        verbose_name="登录账号",
    )
    role = models.CharField(max_length=16, choices=Role.choices, verbose_name="角色")
    workspace = models.ForeignKey(
        Workspace, on_delete=models.PROTECT, related_name="accounts", verbose_name="工作区"
    )
    default_shop = models.ForeignKey(
        Shop, on_delete=models.PROTECT, related_name="accounts", verbose_name="默认店铺"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "本地身份"
        verbose_name_plural = "本地身份"
        ordering = ["id"]

    @property
    def role_label(self) -> str:
        return dict(self.Role.choices).get(self.role, self.role)


class SetupState(models.Model):
    """首次创建本地管理员的单一闸门。

    主键固定为 1，只允许成功插入一次。并发创建时数据库唯一约束保证只有一个事务成功，
    其余事务被拒绝，不会产生第二个本地管理员。
    """

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "首次创建状态"
        verbose_name_plural = "首次创建状态"
