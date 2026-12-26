"""本地身份服务：首次创建管理员、登录会话与身份解析。

约束：
- 身份只来自服务端会话；本模块不读取请求参数里的角色、工作区或店铺。
- 口令交 Django 成熟认证组件处理：默认哈希器存储不可逆摘要，明文不落库、不写日志、不出现在响应。
- 已有本地管理员时再次创建被拒绝；并发创建只允许一个事务成功。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth import authenticate
from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, transaction

from accounts.models import AccountProfile, SetupState
from workspaces.models import Shop, Workspace
from workspaces.services import WorkspaceNotConfigured, create_workspace

WORKSPACE_KINDS = ("demo", "business")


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


@dataclass(frozen=True)
class Identity:
    """一次会话对应的当前身份。"""

    username: str
    role: str
    role_label: str
    workspace: dict
    shop: dict
    source: str

    def to_payload(self) -> dict:
        return {
            "username": self.username,
            "role": self.role,
            "role_label": self.role_label,
            "workspace": self.workspace,
            "shop": self.shop,
            "source": self.source,
        }


@dataclass
class SetupResult:
    """首次创建的结果。"""

    identity: Identity
    workspace_kind: str
    errors: list[str] = field(default_factory=list)


def local_admin_exists() -> bool:
    """本机是否已经存在本地管理员。"""
    return AccountProfile.objects.filter(role=AccountProfile.Role.ADMIN).exists()


def _validate_username(username: str) -> None:
    errors: list[str] = []
    if not username:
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


def create_first_admin(*, username: str, password: str, workspace_kind: str) -> SetupResult:
    """首次创建本地管理员，并按选择建立演示或业务工作区。

    已有本地管理员时抛出 AdminAlreadyExists；并发创建时数据库唯一闸门只允许一个事务成功。
    """
    username = (username or "").strip()
    # 先判定是否已有本地管理员：入口一旦用过就关闭，任何创建请求都明确说明已有管理员，
    # 不再进入重名判断。
    if local_admin_exists() or SetupState.objects.exists():
        raise AdminAlreadyExists("已存在本地管理员，不能重复创建。")
    kind = _validate_workspace_kind(workspace_kind)
    _validate_username(username)
    if not password:
        raise InvalidSetup(["口令不能为空。"])

    try:
        with transaction.atomic():
            # 闸门先落库：唯一主键保证并发创建只有一个事务成功。
            SetupState.objects.create(pk=1)
            workspace, shop = create_workspace(kind)
            user = _create_user(username, password)
            AccountProfile.objects.create(
                user=user,
                role=AccountProfile.Role.ADMIN,
                workspace=workspace,
                default_shop=shop,
            )
    except IntegrityError as exc:
        if local_admin_exists() or SetupState.objects.exists():
            raise AdminAlreadyExists("已存在本地管理员，不能重复创建。") from exc
        if User.objects.filter(username=username).exists():
            raise InvalidSetup(["该账号标识已存在。"]) from exc
        raise
    except OperationalError as exc:
        # 数据库忙或锁冲突：只承认已经存在的管理员，其余按并发拒绝处理。
        if local_admin_exists() or SetupState.objects.exists():
            raise AdminAlreadyExists("已存在本地管理员，不能重复创建。") from exc
        raise

    return SetupResult(identity=identity_for(user), workspace_kind=kind)


def identity_for(user: User) -> Identity:
    """从服务端记录解析当前身份。"""
    try:
        profile = AccountProfile.objects.select_related("workspace", "default_shop").get(user=user)
    except AccountProfile.DoesNotExist as exc:
        raise AccountNotProvisioned("该账号没有绑定工作区记录。") from exc
    workspace: Workspace = profile.workspace
    shop: Shop = profile.default_shop
    source = workspace.source_label
    if not source:
        raise WorkspaceNotConfigured("工作区配置不完整，请检查本机配置后重试。")
    return Identity(
        username=user.get_username(),
        role=profile.role,
        role_label=profile.role_label,
        workspace=workspace.to_payload(),
        shop=shop.to_payload(),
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
    return identity


def logout_session(request) -> None:
    """退出：服务端会话立即失效，原会话标识再次访问受保护入口会被拒绝。"""
    auth_logout(request)
