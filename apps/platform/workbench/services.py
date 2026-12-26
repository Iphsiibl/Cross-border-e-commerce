"""工作台只读投影、范围校验和本地通知发布接口。"""
from __future__ import annotations

from urllib.parse import quote

from django.http import HttpRequest
from django.db.models import Q

from accounts import grants
from accounts.models import WorkspaceMembership
from accounts.services import Scope
from audit.models import AuthorizationEvent
from records import queries as records
from workbench.models import Notification, ScopeEvent
from workspaces.models import Shop

RECENT_LIMIT = 10
OPERATIONS = {
    Notification.Kind.BACKUP_FAILED: "#backup",
    Notification.Kind.TRACE_DEGRADED: "#operations",
    Notification.Kind.SYNC_COMPLETED: "#sync",
}
REASONS = {
    "invalid_input": "输入不合法",
    "role_not_permitted": "授权被拒绝",
    "account_denied": "无法访问该账号",
    "account_exists": "该账号已存在",
    "revision_conflict": "账号已变更，请刷新后重试",
    "record_conflict": "记录已变更，请重读最新版本",
    "record_write_failed": "记录写入失败，请刷新后重试",
    "missing_fields": "记录缺少必填项",
    "scope_denied": "缺少店铺授权",
}


class ScopeDenied(Exception):
    """授权失效、跨范围或资源不可见。"""


def authorized_shops(scope: Scope):
    if scope.workspace.code != scope.identity.workspace["code"]:
        raise ScopeDenied
    return grants.visible_shops(scope)


def selected_shop(request: HttpRequest) -> Shop | None:
    """无显式选择时只在当前授权内选择；撤权后不回退至另一店铺。"""
    scope = request.platform_scope
    shops = authorized_shops(scope)
    if "workbench_shop" in request.session:
        shop = shops.filter(code=request.session["workbench_shop"]).first()
        if not shop:
            raise ScopeDenied
    else:
        shop = shops.filter(pk=scope.shop.pk).first() or shops.first()
    if any(not shop or code != shop.code for code in request.GET.getlist("shop")):
        raise ScopeDenied
    return shop


def require_shop(request: HttpRequest, shop_code: str) -> Shop:
    """供复算与历史直链校验；账号有多店权限也不能跨当前所选范围。"""
    shop = selected_shop(request)
    if not shop or shop.code != shop_code:
        raise ScopeDenied
    return shop


def select_shop(request: HttpRequest, code: object) -> None:
    scope = request.platform_scope
    shops = authorized_shops(scope)
    target = shops.filter(code=code).first() if isinstance(code, str) and code else None
    allowed = target is not None and all(value == code for value in request.GET.getlist("shop"))
    if not allowed:
        try:
            target = selected_shop(request)
        except ScopeDenied:
            target = None
    ScopeEvent.objects.create(
        actor=request.user.username, member=scope.membership, shop=target,
        success=allowed, reason="selected" if allowed else "scope_denied",
    )
    if not allowed:
        raise ScopeDenied
    request.session["workbench_shop"] = code


def record_lists(scope: Scope, shop: Shop | None) -> tuple[list[dict], list[dict]]:
    """只呈现当前授权范围内的最新版本，每组至多 RECENT_LIMIT 条。"""
    if shop is None:
        return [], []
    return records.summaries(scope, shop, RECENT_LIMIT)


def failures(scope: Scope, shop: Shop | None) -> list[dict]:
    """依审计来源区分可见范围，仅返回受控原因文字和带来源前缀的事件键。"""
    sources = {
        "scope": ScopeEvent.objects.filter(member=scope.membership, shop=shop, success=False)
    }
    if grants.is_manager(scope):
        sources["access"] = AuthorizationEvent.objects.filter(
            workspace=scope.workspace, actor=scope.identity.username, success=False,
        )
    items = [
        {"id": f"{name}-{pk}", "time": time, "reason": REASONS.get(reason, "操作未完成")}
        for name, events in sources.items()
        for pk, time, reason in events.values_list("pk", "time", "reason")
    ]
    if shop is not None:
        items.extend(
            {"id": f"record-{event.pk}", "time": event.time, "action": event.action,
             "object_id": event.target_id, "reason": REASONS.get(event.reason, "操作未完成")}
            for event in records.rejected(scope, shop)
        )
    return sorted(items, key=lambda row: row["time"], reverse=True)


def publish_notification(
    *, member: WorkspaceMembership, event_key: str, kind: str,
    shop: Shop | None = None, record_id: str = "",
) -> Notification:
    """生产者在保存业务事件的事务中调用。仅接受固定的事件类型，不接受任意标题和 URL。"""
    if kind not in Notification.Kind.values or not event_key or len(event_key) > 160:
        raise ValueError("无效的通知事件。")
    if kind in OPERATIONS:
        if shop is not None or record_id or "admin" not in member.roles:
            raise ValueError("运维通知只发给本工作区管理员。")
    elif (not shop or shop.workspace_id != member.workspace_id
          or not member.shops.filter(pk=shop.pk).exists()
          or not isinstance(record_id, str) or not record_id.strip() or len(record_id) > 128):
        raise ValueError("复算通知须绑定已授权店铺和有效记录。")
    notice, _ = Notification.objects.get_or_create(
        member=member, event_key=event_key,
        defaults={"shop": shop, "kind": kind, "record_id": record_id},
    )
    if (notice.shop_id, notice.kind, notice.record_id) != (shop.pk if shop else None, kind, record_id):
        raise ValueError("同一事件不能指向不同的通知对象。")
    return notice


def visible_notifications(scope: Scope, shop: Shop | None):
    allowed = Q(pk__in=[])
    if shop is not None:
        allowed |= Q(shop=shop, shop__in=authorized_shops(scope)) & ~Q(kind__in=OPERATIONS)
    if grants.is_manager(scope):
        allowed |= Q(shop__isnull=True, kind__in=OPERATIONS)
    return Notification.objects.filter(allowed, member=scope.membership)


def notice_payload(item: Notification) -> dict:
    return {
        "id": item.pk, "title": item.get_kind_display(), "time": item.time,
        "read": item.read_at is not None,
        "target": OPERATIONS.get(item.kind) or "#record/" + quote(item.record_id, safe=""),
    }
