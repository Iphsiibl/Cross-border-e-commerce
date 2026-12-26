"""工作区建立。工作区取值只来自本机显式配置。"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError

from workspaces.models import Shop, Workspace


class UnknownWorkspaceKind(ValidationError):
    """请求的工作区类型不在允许范围。"""


class WorkspaceNotConfigured(ValidationError):
    """工作区取值尚未确认，缺少本机显式配置。

    业务工作区的编号、显示名、店铺、站点、时区、币种与来源口径未决
    （开放问题 Q-231），缺配置时拒绝创建，不自行填入业务事实。
    """


def _business_config_hint() -> str:
    keys = settings.BUSINESS_WORKSPACE_ENV_KEYS
    return "、".join(keys[key] for key in ("code", "display_name", "shop_code"))


def create_workspace(kind: str) -> tuple[Workspace, Shop]:
    """按工作区类型建立工作区与默认店铺记录。"""
    template = settings.PLATFORM_WORKSPACE_TEMPLATES.get(kind)
    if template is None:
        if kind == "business":
            raise WorkspaceNotConfigured(
                "业务工作区的编号、显示名、店铺、站点、时区、币种与来源尚未确认，"
                "需在本机显式配置后创建。需要的配置项："
                f"{_business_config_hint()}、PLATFORM_BUSINESS_SITE、"
                "PLATFORM_BUSINESS_TIMEZONE、PLATFORM_BUSINESS_CURRENCY、"
                "PLATFORM_BUSINESS_SOURCE_LABEL。"
            )
        raise UnknownWorkspaceKind("工作区类型只能是 demo 或 business。")
    workspace = Workspace.objects.create(
        code=template["code"],
        display_name=template["display_name"],
        kind=kind,
    )
    shop = Shop.objects.create(
        workspace=workspace,
        code=template["shop_code"],
        display_name=template["shop_code"],
        site=template["site"],
        timezone=template["timezone"],
        currency=template["currency"],
    )
    return workspace, shop
