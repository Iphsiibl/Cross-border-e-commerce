"""本地身份服务：首次创建管理员、登录会话、身份解析与工作区作用域。

约束：
- 身份只来自服务端会话；本模块不读取请求参数里的角色、工作区或店铺。
- 工作区作用域只按服务端会话与账号的工作区成员关系判定；请求参数、URL 路径、
  请求头与请求体里自报的工作区编号不得用来获得权限（Q-013、Q-242）。
- 口令交 Django 成熟认证组件处理：默认哈希器存储不可逆摘要，明文不落库、不写日志、
  不出现在响应。
- 已有本地管理员时再次创建被拒绝；并发创建只允许一个事务成功。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field, replace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, transaction

from accounts.models import AccountProfile, DEMO_ROLE, DEMO_USERNAME, SetupState, WorkspaceMembership
from workspaces.models import Shop, Workspace
from workspaces.services import (
    BUSINESS_KEYS,
    WorkspaceNotConfigured,
    create_workspace,
)

logger = logging.getLogger("platform")

WORKSPACE_KINDS = ("demo", "business")
WORKSPACE_VALUES_UNSET = object()

# 越权拒绝的统一原因码：ACC-528、ACC-529、ACC-530、ACC-539 共用（Q-242）。
WORKSPACE_SCOPE_DENIED_CODE = "workspace_scope_mismatch"
SCOPE_DENIED_DETAIL = (
    "当前会话绑定的工作区与请求指定的工作区不一致（工作区范围不匹配），已拒绝访问。"
)

# 请求里可能携带工作区编号的位置：查询参数、URL 路径、请求头与请求体。
WORKSPACE_CODE_KEYS = ("workspace", "workspace_code", "workspace_id")
WORKSPACE_CODE_HEADERS = ("HTTP_X_WORKSPACE", "HTTP_X_WORKSPACE_CODE", "HTTP_X_WORKSPACE_ID")


class AdminAlreadyExists(Exception):
    """已有本地管理员，拒绝再次创建。"""


class InvalidSetup(Exception):
    """创建输入不合法。errors 为可读的拒绝原因，不含口令、口令摘要与内部配置。"""

    def __init__(self, errors: list[str]):
        super().__init__("；".join(errors))
        self.errors = list(errors)


class InvalidCredentials(Exception):
    """账号不存在或口令不正确。"""


class AccountNotProvisioned(Exception):
    """账号没有绑定工作区记录。"""


class WorkspaceScopeDenied(Exception):
    """请求的工作区与当前会话的工作区范围不匹配。"""


class RoleNotPermitted(Exception):
    """当前角色无权执行该动作。"""


class DuplicateAccount(Exception):
    """账号标识重复或并发创建冲突。"""


class DuplicateWorkspace(Exception):
    """工作区编号或类型重复，或并发创建冲突。"""


class IdentitySwitchNotAvailable(Exception):
    """本版本不提供身份切换入口。"""


@dataclass(frozen=True)
class Identity:
    """一次会话对应的当前身份。"""

    username: str
    role: str
    role_label: str
    workspace: dict
    shop: dict
    source: str
    roles: tuple[str, ...]
    actor: str
    can_switch: bool

    def to_payload(self) -> dict:
        return {
            "username": self.username,
            "role": self.role,
            "role_label": self.role_label,
            "workspace": self.workspace,
            "shop": self.shop,
            "source": self.source,
            "roles": self.roles,
            "actions": sorted(actions_for(self.roles)),
            "actor": self.actor,
            "can_switch": self.can_switch,
        }


@dataclass(frozen=True)
class Scope:
    """一次请求的工作区作用域。"""

    identity: Identity
    workspace: Workspace
    role: str
    shop: Shop
    membership: WorkspaceMembership

    @property
    def role_label(self) -> str:
        return dict(AccountProfile.ROLE_CHOICES).get(self.role, self.role)


@dataclass
class SetupResult:
    """首次创建的结果。"""

    identity: Identity
    workspace_kind: str
    errors: list[str] = field(default_factory=list)


@dataclass
class WorkspaceCreation:
    """工作区建立结果。"""

    workspace: Workspace
    shop: Shop
    membership: WorkspaceMembership

    def to_payload(self) -> dict:
        return {
            "workspace": self.workspace.to_payload(),
            "shop": self.shop.to_payload(),
            "membership": {
                "workspace": self.workspace.code,
                "role": self.membership.role,
                "role_label": self.membership.role_label,
            },
        }


def actions_for(roles: tuple[str, ...]) -> set[str]:
    if roles == (DEMO_ROLE,):
        return {"read", "calculate", "save"}
    if not roles or not set(roles) <= set(AccountProfile.Role.values):
        return set()
    actions = {"read"}
    if "admin" in roles:
        actions.update({"manage", "maintain", "backup", "restore", "operations", "trace"})
    if "finance" in roles:
        actions.update({"calculate", "save"})
    return actions


def require_action(member: WorkspaceMembership, action: str) -> None:
    if action not in actions_for(member.roles):
        detail = "缺少财务权限。" if action in {"save", "calculate"} else "缺少管理权限。"
        raise RoleNotPermitted(detail)


def local_admin_exists() -> bool:
    """本机是否已经存在本地管理员。"""
    return SetupState.objects.exists() or AccountProfile.objects.filter(role="admin").exists()


def _validate_username(username: str) -> None:
    errors: list[str] = []
    if username == DEMO_USERNAME:
        errors.append("该标识已保留给内置演示身份。")
    elif not username:
        errors.append("账号标识不能为空。")
    else:
        probe = User(username=username)
        try:
            # 重名由事务内的唯一约束判定，避免抢在管理员闸门前误报输入错误。
            probe.full_clean(
                exclude=["password", "last_login", "date_joined"], validate_unique=False
            )
        except ValidationError as exc:
            errors.extend(exc.messages)
    if errors:
        raise InvalidSetup(errors)


def _validate_workspace_kind(workspace_kind: str) -> str:
    kind = (workspace_kind or "").strip().lower()
    if kind not in WORKSPACE_KINDS:
        raise InvalidSetup(["工作区类型只能是 demo 或 business。"])
    return kind


def _create_user(username: str, password: str) -> User:
    """按 Django 默认口令策略校验后建立账号，口令只存不可逆摘要。"""
    if not password:
        raise InvalidSetup(["口令不能为空。"])
    user = User(username=username)
    try:
        validate_password(password, user=user)
    except ValidationError as exc:
        raise InvalidSetup(list(exc.messages)) from exc
    user.set_password(password)
    user.save()
    return user


def _setup_workspace_values(kind: str, raw: object) -> dict[str, str] | None:
    """仅省略整份表单时读取环境配置。显式值不与环境或演示模板拼接。"""
    if raw is WORKSPACE_VALUES_UNSET:
        return None
    if kind != "business" or not isinstance(raw, dict) or raw.keys() != set(BUSINESS_KEYS):
        raise InvalidSetup(["仅业务工作区可提交完整的七项工作区配置。"])
    values = {}
    for key, value in raw.items():
        field = Shop._meta.get_field("code") if key == "shop_code" else Workspace._meta.get_field(key)
        if (not isinstance(value, str) or not value.isprintable() or not value.strip()
                or len(value.strip()) > field.max_length):
            raise InvalidSetup(["工作区配置须为非空文本，且不能超长或包含控制字符。"])
        values[key] = value.strip()
    if not re.fullmatch("[A-Z]{3}", values["currency"]):
        raise InvalidSetup(["币种须为三个大写英文字母。"])
    try:
        ZoneInfo(values["timezone"])
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise InvalidSetup(["请填写有效的时区名称。"]) from None
    return values


def create_first_admin(
    *, username: str, password: str, workspace_kind: str, workspace_values: object = WORKSPACE_VALUES_UNSET
) -> SetupResult:
    """首次创建本地管理员，并按选择建立演示或业务工作区。

    已有本地管理员时抛出 AdminAlreadyExists；并发创建时数据库唯一闸门只允许一个事务成功。
    """
    username = (username or "").strip()
    # 先判定是否已有本地管理员：入口一旦用过就关闭，任何创建请求都明确说明已有管理员，
    # 不再进入重名判断。
    if local_admin_exists():
        raise AdminAlreadyExists("已存在本地管理员，不能重复创建。")
    kind = _validate_workspace_kind(workspace_kind)
    provided = _setup_workspace_values(kind, workspace_values)
    _validate_username(username)
    if not password:
        raise InvalidSetup(["口令不能为空。"])

    try:
        with transaction.atomic():
            # 闸门先落库：唯一主键保证并发创建只有一个事务成功。
            SetupState.objects.create(pk=1)
            workspace, shop = create_workspace(kind, provided=provided, freeze_source_label=provided is not None)
            user = _create_user(username, password)
            profile = AccountProfile.objects.create(
                user=user,
                role=AccountProfile.Role.ADMIN,
                workspace=workspace,
                default_shop=shop,
            )
            WorkspaceMembership.objects.create(
                account=profile,
                initial_admin=True,
                workspace=workspace,
                role=AccountProfile.Role.ADMIN,
                shop=shop,
            )
    except IntegrityError as exc:
        if local_admin_exists():
            raise AdminAlreadyExists("已存在本地管理员，不能重复创建。") from exc
        if User.objects.filter(username=username).exists():
            raise InvalidSetup(["该账号标识已存在。"]) from exc
        raise
    except OperationalError as exc:
        # 数据库忙或锁冲突：只承认已经存在的管理员，其余按并发拒绝处理。
        if local_admin_exists():
            raise AdminAlreadyExists("已存在本地管理员，不能重复创建。") from exc
        raise

    return SetupResult(identity=identity_for(user), workspace_kind=kind)


def identity_for(user: User) -> Identity:
    """从服务端记录解析当前身份。"""
    try:
        profile = AccountProfile.objects.select_related("workspace", "default_shop").get(user=user)
    except AccountProfile.DoesNotExist as exc:
        raise AccountNotProvisioned("该账号没有绑定工作区记录。") from exc
    member = WorkspaceMembership.objects.select_related("shop", "workspace").filter(
        account=profile, workspace=profile.workspace, is_active=True, workspace__is_active=True
    ).first()
    if (not user.is_active or not profile.is_active or not member
            or member.shop.workspace_id != member.workspace_id or not actions_for(member.roles)):
        raise AccountNotProvisioned("账号或授权已失效。")
    workspace = member.workspace
    if member.role == DEMO_ROLE and (
        user.username != DEMO_USERNAME or workspace.kind != Workspace.Kind.DEMO
    ):
        raise AccountNotProvisioned("演示身份仅在演示工作区可用。")
    shop = member.shop
    demo_label = (member.initial_admin and workspace.kind == "demo"
                  and shop.code == settings.PLATFORM_DEMO_SHOP_CODE)
    show_label = demo_label or member.shops.filter(pk=shop.pk).exists()
    if member.initial_admin and member.revision == 1 and workspace.kind == "business":
        show_label = True
    source = workspace.resolved_source_label
    if not source:
        raise WorkspaceNotConfigured("工作区配置不完整，请检查本机配置后重试。")
    return Identity(
        username=user.get_username(),
        role=member.role,
        roles=member.roles,
        role_label="、".join(dict(AccountProfile.ROLE_CHOICES)[r] for r in member.roles),
        actor=user.get_username(),
        can_switch=workspace.kind == Workspace.Kind.DEMO and "admin" in member.roles,
        workspace=workspace.to_payload(),
        shop=shop.to_payload() if show_label else {},
        source=source,
    )


def login_with_password(request, *, username: str, password: str) -> Identity:
    """用本地口令登录并建立服务端会话。口令不正确时不建立会话。"""
    username = (username or "").strip()
    user = authenticate(request, username=username, password=password or "")
    if user is None:
        raise InvalidCredentials("账号或口令不正确。")
    identity = identity_for(user)
    auth_login(request, user)
    request.session.pop("demo_user_id", None)
    request.session.pop("workbench_shop", None)
    return identity


def logout_session(request) -> None:
    """退出：服务端会话立即失效，原会话标识再次访问受保护入口会被拒绝。"""
    auth_logout(request)


# --- 工作区作用域 ------------------------------------------------------------


def requested_workspace_codes(request, path_code: str | None = None) -> list[str]:
    """收集请求里显式写入的工作区编号。

    覆盖查询参数、URL 路径、请求头与请求体四种载体；任何一种载体带出的
    他人工作区编号都必须被拒绝。
    """
    codes: list[str] = []
    if path_code:
        codes.append(str(path_code).strip())
    for key in WORKSPACE_CODE_KEYS:
        codes.extend(value.strip() for value in request.GET.getlist(key))
    for header in WORKSPACE_CODE_HEADERS:
        value = request.META.get(header)
        if value:
            codes.append(str(value).strip())
    payload = _json_body(request)
    if isinstance(payload, dict):
        for key in WORKSPACE_CODE_KEYS:
            value = payload.get(key)
            if key in payload:
                if not isinstance(value, str) or not value.strip():
                    raise WorkspaceScopeDenied(SCOPE_DENIED_DETAIL)
                codes.append(value.strip())
    if any(not code for code in codes):
        raise WorkspaceScopeDenied(SCOPE_DENIED_DETAIL)
    return codes


def _json_body(request) -> object:
    """读取请求体的 JSON 对象。读不到或不是对象时返回 None。"""
    raw = request.body
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def resolve_scope(user: User, *, requested_codes: list[str] | None = None) -> Scope:
    """按服务端会话与工作区成员关系解析请求作用域。

    显式指定的工作区编号必须是当前账号的有效成员工作区；不存在、已失效或
    属于他人工作区时一律拒绝，不回退为全量读取。
    """
    identity = identity_for(user)
    profile = user.platform_profile
    memberships = list(
        WorkspaceMembership.objects.filter(account=profile, is_active=True)
        .select_related("workspace", "shop")
        .order_by("workspace__code")
    )
    by_code = {item.workspace.code: item for item in memberships}

    codes = [code for code in (requested_codes or []) if code]
    if len(set(codes)) > 1:
        raise WorkspaceScopeDenied(SCOPE_DENIED_DETAIL)
    membership: WorkspaceMembership | None = None
    if codes:
        for code in codes:
            candidate = by_code.get(code)
            if candidate is None or not candidate.workspace.is_active:
                raise WorkspaceScopeDenied(SCOPE_DENIED_DETAIL)
            if membership is None:
                membership = candidate
    else:
        membership = by_code.get(identity.workspace["code"])
        if membership is None or not membership.workspace.is_active:
            raise WorkspaceScopeDenied(SCOPE_DENIED_DETAIL)

    if not actions_for(membership.roles) or membership.shop.workspace_id != membership.workspace_id:
        raise WorkspaceScopeDenied(SCOPE_DENIED_DETAIL)
    return Scope(
        identity=identity,
        workspace=membership.workspace,
        role=membership.role,
        shop=membership.shop,
        membership=membership,
    )


def session_scope(request, requested_codes: list[str]) -> Scope:
    """每次访问从数据库重验原操作者和当前身份，失效时禁止退回管理员权限。"""
    target_id = request.session.get("demo_user_id")
    if target_id is None:
        return resolve_scope(request.user, requested_codes=requested_codes)

    actor = identity_for(request.user)
    if not actor.can_switch:
        raise AccountNotProvisioned("演示身份授权已失效。")
    target = User.objects.filter(pk=target_id, is_active=True).first()
    if not target:
        raise AccountNotProvisioned("演示身份已失效。")
    scope = resolve_scope(target, requested_codes=requested_codes)
    if (scope.workspace.kind != Workspace.Kind.DEMO or scope.identity.workspace != actor.workspace
            or "admin" in scope.membership.roles):
        raise WorkspaceScopeDenied(SCOPE_DENIED_DETAIL)
    return replace(scope, identity=replace(scope.identity, actor=actor.username, can_switch=True))


def log_scope_denial(request, detail: str) -> None:
    """记录越权拒绝。

    日志只留操作者与入口路径，不记口令、口令摘要、会话凭据、内部堆栈与内部配置。
    """
    actor = getattr(request.user, "username", "")
    logger.warning("workspace_scope_denied actor=%s path=%s reason=%s", actor, request.path, detail)


# --- 第二个工作区与账号 ------------------------------------------------------


def create_workspace_for_admin(scope: Scope, *, kind: str, provided: dict | None = None) -> WorkspaceCreation:
    """管理员在已登录状态下建立第二个工作区，并成为该工作区的管理员成员。

    取值只来自管理员显式提供的值与本机显式配置；同一类型或同一编号重复、
    或并发创建时按唯一性拒绝，不覆盖原记录（Q-230、Q-231、Q-248）。
    """
    require_action(scope.membership, "manage")
    try:
        with transaction.atomic():
            workspace, shop = create_workspace(kind, provided=provided, freeze_source_label=True)
            membership = WorkspaceMembership.objects.create(
                account=scope.membership.account,
                workspace=workspace,
                role=AccountProfile.Role.ADMIN,
                shop=shop,
            )
            membership.shops.add(shop)
    except IntegrityError as exc:
        raise DuplicateWorkspace("同一类型或同一编号的工作区已存在，未覆盖原记录。") from exc
    except OperationalError as exc:
        raise DuplicateWorkspace("并发创建工作区冲突，请重试。") from exc
    return WorkspaceCreation(workspace=workspace, shop=shop, membership=membership)


def switch_identity(scope: Scope, *, target_username: str) -> None:
    """身份切换入口。

    本版本不提供身份切换：目标身份必须落在当前工作区范围内，否则按越权拒绝；
    落在范围内时也拒绝建立切换会话——切换到演示身份或演示工作区的入口
    本版不提供（ACC-532）。
    """
    target = AccountProfile.objects.filter(user__username=(target_username or "").strip()).first()
    if target is None or not WorkspaceMembership.objects.filter(
        account=target, workspace=scope.workspace, is_active=True
    ).exists():
        raise WorkspaceScopeDenied(SCOPE_DENIED_DETAIL)
    raise IdentitySwitchNotAvailable("本版本不提供身份切换入口，切换请求已被拒绝。")
