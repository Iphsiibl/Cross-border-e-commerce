"""本地身份记录。身份来自服务端会话，角色与工作区不来自请求参数。"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from workspaces.models import Shop, Workspace


DEMO_USERNAME = "demo-operator"
DEMO_ROLE = "demo"
DEMO_LABEL = "演示测试身份"


class AccountProfile(models.Model):
    """账号在本机平台中的身份：状态、角色、工作区与默认店铺绑定。"""

    class Role(models.TextChoices):
        # 平台角色清单为管理员、财务、查看者三个，与 V1.0 供应链业务角色不是同一套（Q-243）。
        ADMIN = "admin", "管理员"
        FINANCE = "finance", "财务"
        VIEWER = "viewer", "查看者"

    # 内置身份独立于可配置角色，普通创建、改权不能赋予。
    ROLE_CHOICES = [*Role.choices, (DEMO_ROLE, DEMO_LABEL)]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="platform_profile",
        verbose_name="登录账号",
    )
    role = models.CharField(max_length=16, choices=ROLE_CHOICES, verbose_name="角色")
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
        return dict(self.ROLE_CHOICES).get(self.role, self.role)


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
    role = models.CharField(max_length=16, choices=AccountProfile.ROLE_CHOICES, verbose_name="工作区内角色")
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
        return dict(AccountProfile.ROLE_CHOICES).get(self.role, self.role)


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


class IdentitySwitchEvent(models.Model):
    """记录原登录操作者与切换前的角色，不存口令、会话键、自由文本。"""
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    actor = models.CharField(max_length=150)
    previous_username = models.CharField(max_length=150)
    previous_role = models.CharField(max_length=16)
    time = models.DateTimeField(auto_now_add=True)
    object_id = models.CharField(max_length=150)
    action = models.CharField(max_length=32, default="switch_identity")
    version = models.CharField(max_length=12, default="不适用")
    success = models.BooleanField()
    reason = models.CharField(max_length=64)

    class Meta:
        ordering = ["id"]
