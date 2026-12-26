"""工作区建立与工作区范围内的读取。

口径说明：
- 业务工作区不设默认编号、显示名、站点、时区、币种与来源标注，一律取本机显式配置
  或管理员显式提供的值；缺任一必需取值时拒绝创建，不写入任何业务事实（Q-231）。
- 同一类型只保留一个工作区；编号重复或并发创建按唯一性拒绝（Q-230、Q-248）。
- 站点、时区与币种只来自本机显式配置，不按浏览器语言或地区推断。
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError

from workspaces.models import Shop, Warehouse, Workspace

BUSINESS_KEYS = tuple(settings.BUSINESS_WORKSPACE_ENV_KEYS)
WORKSPACE_KINDS = ("demo", "business")

# 必需取值：取不到就拒绝创建，不写入任何业务事实（Q-231）。
REQUIRED_WORKSPACE_VALUES = ("display_name", "site", "timezone", "currency")

# 取值来源键与本机显式配置项的对应关系，用于给出可读的缺配置提示。
_VALUE_ENV_KEYS = {
    "demo": {
        "code": "PLATFORM_DEMO_SHOP_CODE 之外的固定编号 DEMO",
        "display_name": "PLATFORM_DEMO_WORKSPACE_NAME",
        "shop_code": "PLATFORM_DEMO_SHOP_CODE",
        "site": "PLATFORM_DEMO_SITE",
        "timezone": "PLATFORM_DEMO_TIMEZONE",
        "currency": "PLATFORM_DEMO_CURRENCY",
        "source_label": "PLATFORM_DEMO_SOURCE_LABEL",
    },
    "business": {
        "code": "PLATFORM_BUSINESS_WORKSPACE_CODE",
        "display_name": "PLATFORM_BUSINESS_WORKSPACE_NAME",
        "shop_code": "PLATFORM_BUSINESS_SHOP_CODE",
        "site": "PLATFORM_BUSINESS_SITE",
        "timezone": "PLATFORM_BUSINESS_TIMEZONE",
        "currency": "PLATFORM_BUSINESS_CURRENCY",
        "source_label": "PLATFORM_BUSINESS_SOURCE_LABEL",
    },
}

_VALUE_LABELS = {
    "code": "编号",
    "display_name": "显示名",
    "shop_code": "店铺编号",
    "site": "站点",
    "timezone": "时区",
    "currency": "币种",
    "source_label": "来源标注",
}


class UnknownWorkspaceKind(ValidationError):
    """请求的工作区类型不在允许范围。"""


class WorkspaceNotConfigured(ValidationError):
    """工作区取值尚未确认，缺少本机显式配置或管理员显式提供的值。

    业务工作区的编号、显示名、店铺、站点、时区、币种与来源标注一律取本机显式
    配置（Q-231），缺配置时不自行填入任何业务事实。
    """


class DuplicateWorkspace(ValidationError):
    """同一类型或同一编号的工作区已存在。"""


def _business_config_hint(kind: str) -> str:
    keys = _VALUE_ENV_KEYS.get(kind, _VALUE_ENV_KEYS["business"])
    return "、".join(keys[key] for key in ("code", "display_name", "shop_code"))


def resolve_workspace_values(kind: str, provided: dict | None = None) -> dict:
    """按「管理员显式提供 > 本机显式配置」解析工作区取值。

    返回 {"values": 取值, "missing": 缺失的必需取值}。没有任何默认值：
    必需取值取不到时列出缺失项，由调用方拒绝创建。
    """
    template = settings.PLATFORM_WORKSPACE_TEMPLATES.get(kind) or {}
    explicit = {
        key: (str(value).strip() if value is not None else "")
        for key, value in (provided or {}).items()
    }
    values: dict[str, str] = {}
    for key in ("code", "display_name", "site", "timezone", "currency", "source_label", "shop_code"):
        value = explicit.get(key) or ""
        if not value:
            value = (template.get(key) or "").strip()
        values[key] = value
    required = BUSINESS_KEYS if kind == "business" else REQUIRED_WORKSPACE_VALUES
    missing = [key for key in required if not values[key]]
    return {"values": values, "missing": missing}


def _missing_message(kind: str, missing: list[str]) -> str:
    labels = "、".join(_VALUE_LABELS.get(key, key) for key in missing)
    keys = _VALUE_ENV_KEYS.get(kind, _VALUE_ENV_KEYS["business"])
    env_keys = "、".join(keys.get(key, key) for key in missing)
    return (
        f"{'演示' if kind == 'demo' else '业务'}工作区的 {labels} 尚未确认，"
        "需在本机显式配置或由管理员显式提供后创建。"
        f"需要的配置项：{env_keys}、{_business_config_hint(kind)}。"
    )


def _generated_code(kind: str) -> str:
    """未显式提供编号时给出的稳定编号。

    编号是平台分配的技术标识，不代表任何业务事实；业务取值仍只来自显式来源。
    """
    return f"WS-{kind.upper()}-{uuid.uuid4().hex[:6].upper()}"


def create_workspace(
    kind: str, *, provided: dict | None = None, freeze_source_label: bool = False
) -> tuple[Workspace, Shop]:
    """按显式来源建立工作区与其默认店铺记录。

    取值来源只有两处：管理员显式提供的值与本机显式配置；两者都没有时拒绝创建。
    编号或类型重复时由数据库唯一约束拒绝，调用方据此返回可读结论。

    freeze_source_label 为真时把来源标注固化在记录上（第二个工作区）；
    首次创建流程建立的工作区留空并按本机配置动态解析，配置被移除时来源标注随之失效。
    """
    if kind not in WORKSPACE_KINDS:
        raise UnknownWorkspaceKind("工作区类型只能是 demo 或 business。")

    resolved = resolve_workspace_values(kind, provided)
    missing = resolved["missing"]
    if missing:
        raise WorkspaceNotConfigured(_missing_message(kind, missing))
    values = resolved["values"]

    code = values["code"] or _generated_code(kind)
    shop_code = values["shop_code"] or f"{code}-01"
    source_label = ""
    if freeze_source_label:
        source_label = values["source_label"] or ("演示" if kind == "demo" else "业务")

    workspace = Workspace.objects.create(
        code=code,
        display_name=values["display_name"],
        kind=kind,
        site=values["site"],
        timezone=values["timezone"],
        currency=values["currency"],
        source_label=source_label,
    )
    shop = Shop.objects.create(
        workspace=workspace,
        code=shop_code,
        display_name=values.get("shop_display_name") or shop_code,
        site=values["site"],
        timezone=values["timezone"],
        currency=values["currency"],
    )
    return workspace, shop


def list_shops(workspace: Workspace) -> list[Shop]:
    """本工作区的店铺集合。先按工作区过滤，再交给调用方计数。"""
    return list(Shop.objects.filter(workspace=workspace).order_by("code"))


def list_warehouses(workspace: Workspace) -> list[Warehouse]:
    """本工作区的仓库集合。先按工作区过滤，再交给调用方计数。"""
    return list(Warehouse.objects.filter(workspace=workspace).order_by("code"))


def shop_in_workspace(workspace: Workspace, code: str) -> Shop | None:
    """取本工作区内的店铺。"""
    return Shop.objects.filter(workspace=workspace, code=code).first()
