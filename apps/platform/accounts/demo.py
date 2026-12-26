"""演示工作台专属身份。真实登录用户始终保留在 Django 会话中。"""
from __future__ import annotations

import secrets
import sys
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.db import DatabaseError, IntegrityError, transaction
from django.views.decorators.http import require_GET, require_POST

from accounts import services
from accounts.http import BadRequest, error_response, json_response, protected, read_payload
from accounts.models import (
    AccountProfile, DEMO_ROLE, DEMO_USERNAME, IdentitySwitchEvent, WorkspaceMembership,
)
from workspaces.models import Shop, Workspace


def has_console() -> bool:
    # 容器启动输出可能会被收集，未连接交互终端时绝不打印。
    return bool(sys.stdout and sys.stdout.isatty())


def print_password(password: str) -> None:
    print(f"演示账号 {DEMO_USERNAME} 的一次性初始口令：{password}", flush=True)


def issue_password(user: User) -> bool:
    """仅首次有本地终端时启用口令，事务提交后一次性交付。"""
    if not has_console() or user.has_usable_password():
        return False
    password = "D-" + secrets.token_urlsafe(24)
    validate_password(password, user=user)
    previous = user.password
    user.set_password(password)
    if not User.objects.filter(pk=user.pk, password=previous).update(password=user.password):
        return False
    transaction.on_commit(lambda: print_password(password))
    return True


def _provision(workspace: Workspace) -> None:
    """演示工作台首次启动建立受限账号。并发首访由账号唯一约束仲裁。"""
    existing = User.objects.filter(username=DEMO_USERNAME)
    user = existing.first()
    if user and (user.is_active or user.is_staff or user.is_superuser):
        return
    shop = Shop.objects.filter(workspace=workspace, code=settings.PLATFORM_DEMO_SHOP_CODE).first()
    if not shop:
        raise services.AccountNotProvisioned("缺少演示店铺。")
    try:
        with transaction.atomic():
            if user is None:
                user = User.objects.create_user(username=DEMO_USERNAME, password=None)
            else:
                # 恢复到首次演示前会留下禁用的认证行。保留主键供副本回切，原子认领并废弃旧口令。
                # 有档案的停用账号属于显式管理决定，不得重新启用。
                orphan = existing.filter(pk=user.pk, is_active=False, is_staff=False, is_superuser=False)
                orphan = orphan.exclude(pk__in=AccountProfile.objects.values("user_id"))
                user.set_unusable_password()
                if not orphan.update(is_active=True, password=user.password):
                    return
                user.is_active = True
            profile = AccountProfile.objects.create(
                user=user, role=DEMO_ROLE, workspace=workspace, default_shop=shop
            )
            member = WorkspaceMembership.objects.create(
                account=profile, workspace=workspace, role=DEMO_ROLE, shop=shop
            )
            member.shops.add(shop)
            issue_password(user)
    except IntegrityError:
        if not existing.exists():
            raise


def _allowed(request) -> bool:
    scope = request.platform_scope
    return scope.workspace.kind == Workspace.Kind.DEMO and scope.identity.can_switch


def _targets(request):
    workspace = request.platform_scope.workspace
    members = WorkspaceMembership.objects.filter(
        workspace=workspace, account__workspace=workspace, is_active=True,
        account__is_active=True, account__user__is_active=True, shop__workspace=workspace,
    ).select_related("account__user", "shop")
    for member in members:
        user = member.account.user
        if user.pk != request.user.pk and "admin" in member.roles:
            continue
        if user.username == DEMO_USERNAME and member.role != DEMO_ROLE:
            continue
        if member.role == DEMO_ROLE and user.username != DEMO_USERNAME:
            continue
        if services.actions_for(member.roles):
            yield member


def _denied():
    return error_response("identity_switch_denied", "该演示身份不可用或没有切换权限。", 403)


@require_GET
@protected
def choices(request):
    if not _allowed(request):
        return _denied()
    # 浏览器跨站导航不得触发首次初始化。
    if request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
        return _denied()
    for key in ("Origin", "Referer"):
        if key in request.headers:
            try:
                origin = urlsplit(request.headers[key])
            except ValueError:
                return _denied()
            if (origin.scheme, origin.netloc) != (request.scheme, request.get_host()):
                return _denied()
    try:
        _provision(request.platform_scope.workspace)
    except services.AccountNotProvisioned:
        return _denied()
    except DatabaseError:
        return error_response("identity_unavailable", "演示身份初始化失败。", 503)
    return json_response({"items": [
        {"username": m.account.user.username, "role_label": m.role_label}
        for m in _targets(request)
    ]})


@require_POST
@protected
def switch(request):
    scope = request.platform_scope
    try:
        username = read_payload(request).get("username")
    except BadRequest as exc:
        return error_response("invalid_input", str(exc), 400)
    if scope.workspace.kind != Workspace.Kind.DEMO:
        return _denied()
    target = None
    if _allowed(request):
        target = next((m.account.user for m in _targets(request)
                       if m.account.user.username == username), None)
    try:
        with transaction.atomic():
            IdentitySwitchEvent.objects.create(
                workspace=scope.workspace, actor=scope.identity.actor,
                previous_username=scope.identity.username, previous_role=scope.identity.role,
                object_id=target.username if target else "不可用",
                success=target is not None, reason="切换成功" if target else "身份不可用或无权限",
            )
            if not target:
                return _denied()
            if target.pk == request.user.pk:
                request.session.pop("demo_user_id", None)
            else:
                request.session["demo_user_id"] = target.pk
            request.session.pop("workbench_shop", None)
            identity = services.session_scope(request, []).identity
            # 数据库会话与审计在同一事务中提交，不再交中间件重复保存。
            request.session.save()
            request.session.modified = False
    except (services.AccountNotProvisioned, services.WorkspaceScopeDenied):
        request.session.modified = False
        return _denied()
    except DatabaseError:
        request.session.modified = False
        return error_response("switch_failed", "保存会话或审计失败，身份未切换。", 503)
    return json_response(identity.to_payload())
