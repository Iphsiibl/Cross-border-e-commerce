"""边界：非法角色、非法操作、身份不明一律按拒绝处理，不得崩溃。

FR-036 要求身份不明或越权抛 PermissionDenied。非法输入同样不得暴露
KeyError、AttributeError 这类实现细节，否则调用方无法按拒绝处理。
"""

import pytest

from src.access.scope import (
    Action,
    ControlledIdentity,
    ErpAuthorization,
    ErpRegistry,
    PermissionDenied,
    Role,
    authorize,
    effective_stores,
    filter_records,
    require_erp_interface,
)


def bypass_identity(role: object) -> ControlledIdentity:
    """构造绕过 ``__post_init__`` 校验的身份，模拟被污染的内部状态。"""
    identity = ControlledIdentity.__new__(ControlledIdentity)
    object.__setattr__(identity, "identity_id", "id-bypass")
    object.__setattr__(identity, "role", role)
    object.__setattr__(identity, "stores", frozenset({"STORE-A"}))
    object.__setattr__(identity, "approver_nodes", frozenset())
    return identity


class TestInvalidRole:
    @pytest.mark.parametrize(
        "invalid_role",
        ["planner", None, 123, 1.0, ["planner"], Role],
    )
    def test_role_must_be_role_instance(self, invalid_role):
        """角色必须是 Role 实例；字符串或数字一律按拒绝处理。"""
        with pytest.raises(PermissionDenied):
            ControlledIdentity("id-x", invalid_role, frozenset({"STORE-A"}))

    def test_valid_role_is_accepted(self):
        identity = ControlledIdentity("id-x", Role.PLANNER, frozenset({"STORE-A"}))

        assert identity.role is Role.PLANNER

    def test_authorize_denies_identity_with_invalid_role(self):
        """即使内部状态被污染，授权判定也不得抛 KeyError。"""
        with pytest.raises(PermissionDenied):
            authorize(bypass_identity("planner"), Action.RUN)

    def test_authorize_denies_identity_with_none_role(self):
        with pytest.raises(PermissionDenied):
            authorize(bypass_identity(None), Action.READ)


class TestInvalidAction:
    @pytest.mark.parametrize("invalid_action", ["run", "read", None, 123, 1.0])
    def test_invalid_action_is_denied(self, invalid_action):
        """非法操作类别按拒绝处理，不得抛 AttributeError。"""
        identity = ControlledIdentity("id-x", Role.PLANNER, frozenset({"STORE-A"}))

        with pytest.raises(PermissionDenied):
            authorize(identity, invalid_action)

    def test_valid_action_is_accepted(self):
        identity = ControlledIdentity("id-x", Role.PLANNER, frozenset({"STORE-A"}))

        authorize(identity, Action.RUN)


class TestUnknownIdentity:
    @pytest.mark.parametrize(
        "unknown_identity",
        [None, "id-planner", 123, 1.0, object()],
    )
    def test_authorize_denies_unknown_identity(self, unknown_identity):
        with pytest.raises(PermissionDenied):
            authorize(unknown_identity, Action.RUN)

    def test_erp_authorization_denies_unknown_identity(self):
        registry = ErpRegistry({})

        with pytest.raises(PermissionDenied):
            registry.authorization_for(None)

    def test_effective_stores_denies_unknown_identity(self):
        authorization = ErpAuthorization(
            stores=frozenset({"STORE-A"}),
            allowed_interfaces=frozenset({"sales"}),
        )

        with pytest.raises(PermissionDenied):
            effective_stores(None, authorization)

    def test_effective_stores_denies_invalid_authorization(self):
        identity = ControlledIdentity("id-x", Role.PLANNER, frozenset({"STORE-A"}))

        with pytest.raises(PermissionDenied):
            effective_stores(identity, None)

    def test_require_erp_interface_denies_invalid_authorization(self):
        with pytest.raises(PermissionDenied):
            require_erp_interface(None, "sales")

    def test_filter_records_denies_missing_store_scope(self):
        with pytest.raises(PermissionDenied):
            filter_records([], None)


class TestDeniedErrorsAreNotImplementationLeaks:
    @pytest.mark.parametrize(
        "call",
        [
            lambda: ControlledIdentity("id-x", "planner", frozenset()),
            lambda: authorize(
                ControlledIdentity("id-x", Role.PLANNER, frozenset()), "run"
            ),
            lambda: authorize(None, Action.RUN),
            lambda: ErpRegistry({}).authorization_for(None),
            lambda: effective_stores(
                None, ErpAuthorization(stores=frozenset({"STORE-A"}))
            ),
        ],
    )
    def test_only_permission_denied_is_raised(self, call):
        """拒绝路径只抛 PermissionDenied，不泄露 KeyError / AttributeError。"""
        with pytest.raises(PermissionDenied) as excinfo:
            call()

        assert not isinstance(excinfo.value, (KeyError, AttributeError, TypeError))


@pytest.mark.parametrize("operation", ["run", "erp", "scope"])
def test_blank_identity_id_rejected_at_authorization_boundary(operation):
    identity = bypass_identity(Role.PLANNER)
    object.__setattr__(identity, "identity_id", " ")
    grant = ErpAuthorization(frozenset({"STORE-A"}))
    with pytest.raises(PermissionDenied):
        if operation == "run":
            authorize(identity, Action.RUN)
        elif operation == "erp":
            ErpRegistry({" ": grant}).authorization_for(identity)
        else:
            effective_stores(identity, grant)
