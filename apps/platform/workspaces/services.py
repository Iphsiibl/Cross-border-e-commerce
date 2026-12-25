"""工作区建立。演示区与业务区都从本机显式配置取值。"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError

from workspaces.models import Shop, Workspace


class UnknownWorkspaceKind(ValidationError):
    """请求的工作区类型不在允许范围。"""


def create_workspace(kind: str) -> tuple[Workspace, Shop]:
    """按工作区类型建立工作区与默认店铺记录。"""
    template = settings.PLATFORM_WORKSPACE_TEMPLATES.get(kind)
    if template is None:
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
