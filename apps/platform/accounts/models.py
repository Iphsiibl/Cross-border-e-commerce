"""本地身份记录。身份来自服务端会话，角色与工作区不来自请求参数。"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from workspaces.models import Shop, Workspace


class AccountProfile(models.Model):
    """账号在本机平台中的身份：状态、角色、工作区与默认店铺绑定。"""

    class Role(models.TextChoices):
        # 平台角色清单为管理员、财务、查看者三个，与 V1.0 供应链业务角色不是同一套（Q-243）。
        ADMIN = "admin", "管理员"
        FINANCE = "finance", "财务"
        VIEWER = "viewer", "查看者"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="platform_profile",
        verbose_name="登录账号",
    )
    role = models.CharField(max_length=16, choices=Role.choices, verbose_name="角色")
    # 会话绑定的当前工作区；账号可同时属于多个工作区，见 WorkspaceMembership。
    workspace = models.ForeignKey(
        Workspace, on_delete=models.PROTECT, related_name="accounts", verbose_name="工作区"
    )
    default_shop = models.ForeignKey(
        Shop, on_delete=models.PROTECT, related_name="accounts", verbose_name="默认店铺"
    )
    is_active = models.BooleanField(default=True, verbose_name="是否启用")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "本地身份"
        verbose_name_plural = "本地身份"
        ordering = ["id"]

    @property
    def role_label(self) -> str:
        return dict(self.Role.choices).get(self.role, self.role)


class WorkspaceMembership(models.Model):
    """账号在工作区中的成员关系与授权。

    同一个账号可以同时属于多个工作区，并按各工作区分别授权（Q-230）。
    管理员创建业务工作区时自动成为该工作区的管理员成员，不设独立管理员账号。
    """

    account = models.ForeignKey(
        AccountProfile, on_delete=models.CASCADE, related_name="workspace_memberships", verbose_name="账号"
    )
    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="memberships", verbose_name="工作区"
    )
    role = models.CharField(max_length=16, choices=AccountProfile.Role.choices, verbose_name="工作区内角色")
    shop = models.ForeignKey(
        Shop, on_delete=models.PROTECT, related_name="memberships", verbose_name="绑定店铺"
    )
    # 主角色与默认店铺保留旧接口。默认店铺本身不授予数据权限。
    extra_roles = models.JSONField(default=list)
    revision = models.PositiveIntegerField(default=1)
    shops = models.ManyToManyField(Shop, related_name="authorized_members", blank=True)
    initial_admin = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True, verbose_name="是否有效")

    @property
    def roles(self) -> tuple[str, ...]:
        return (self.role, *self.extra_roles)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "工作区成员"
        verbose_name_plural = "工作区成员"
        ordering = ["workspace__code", "account_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "workspace"], name="uniq_membership_account_workspace"
            )
        ]

    @property
    def role_label(self) -> str:
        return dict(AccountProfile.Role.choices).get(self.role, self.role)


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


class WarehouseGrant(models.Model):
    """显式本地店仓组合。"""
    membership = models.ForeignKey(WorkspaceMembership, on_delete=models.CASCADE)
    shop = models.ForeignKey(Shop, on_delete=models.CASCADE)
    warehouse = models.ForeignKey("workspaces.Warehouse", on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["membership", "shop", "warehouse"], name="unique_local_warehouse_grant"
        )]


class ErpGrant(models.Model):
    """可信侧提供的授权映射。平台账号管理请求不得写入此表，空仓库仅代表店铺。"""
    membership = models.ForeignKey(WorkspaceMembership, on_delete=models.CASCADE)
    shop = models.ForeignKey(Shop, on_delete=models.CASCADE)
    warehouse = models.ForeignKey("workspaces.Warehouse", null=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["membership", "shop", "warehouse"], name="unique_erp_warehouse_grant"
        )]
