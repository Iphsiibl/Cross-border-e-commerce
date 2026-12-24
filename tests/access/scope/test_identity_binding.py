"""ACC-224：受控身份由服务端密钥绑定，伪造角色与伪造密钥均被拒。

请求体或 CLI 参数自报的角色不参与判定；系统不提供提权或备用凭据的重试
路径，因此「是否换账号重试」用绑定表查询记录断言，而不是重复调用同一纯函数。
"""

import pytest

from src.access.scope import (
    Action,
    ControlledIdentity,
    IdentityRegistry,
    PermissionDenied,
    Role,
)

from support import CountingIdentityRegistry, FakeWriteState, initiate


def make_bindings() -> dict:
    """受控测试环境充当服务端，注入密钥到身份的绑定表。"""
    return {
        "server-key-planner": ControlledIdentity(
            identity_id="id-planner",
            role=Role.PLANNER,
            stores=frozenset({"STORE-A"}),
        ),
        "server-key-viewer": ControlledIdentity(
            identity_id="id-viewer",
            role=Role.VIEWER,
            stores=frozenset({"STORE-A"}),
        ),
    }


def make_registry() -> CountingIdentityRegistry:
    return CountingIdentityRegistry(make_bindings())


class TestKeyResolution:
    def test_valid_key_resolves_bound_identity(self):
        identity = make_registry().resolve("server-key-planner")

        assert identity.identity_id == "id-planner"
        assert identity.role is Role.PLANNER
        assert identity.stores == frozenset({"STORE-A"})

    def test_resolve_is_idempotent_for_the_same_key(self):
        registry = make_registry()

        first = registry.resolve("server-key-viewer")
        second = registry.resolve("server-key-viewer")

        assert first == second

    @pytest.mark.parametrize("missing_key", [None, ""])
    def test_missing_credential_is_denied(self, missing_key):
        """身份不明或凭据缺失视为拒绝。"""
        with pytest.raises(PermissionDenied):
            make_registry().resolve(missing_key)

    def test_forged_key_is_denied(self):
        with pytest.raises(PermissionDenied):
            make_registry().resolve("forged-key")

    def test_empty_registry_denies_every_key(self):
        registry = IdentityRegistry({})

        with pytest.raises(PermissionDenied):
            registry.resolve("any-key")


class TestSelfReportedRoleIgnored:
    def test_request_body_claiming_role_does_not_change_binding(self):
        """服务端绑定为 viewer，请求体自报 role=planner 时仍解析为 viewer。"""
        identity = make_registry().resolve(
            "server-key-viewer", claimed_role="planner"
        )

        assert identity.role is Role.VIEWER

    def test_cli_argument_claiming_role_does_not_change_binding(self):
        """CLI 参数自报角色走同一 claims 通道，一律忽略。"""
        identity = make_registry().resolve(
            "server-key-viewer", claimed_role=Role.PLANNER
        )

        assert identity.role is Role.VIEWER

    def test_claimed_role_does_not_affect_other_identities(self):
        """一次自报不污染绑定表，后续请求仍按绑定解析。"""
        registry = make_registry()
        registry.resolve("server-key-viewer", claimed_role="planner")

        assert registry.resolve("server-key-viewer").role is Role.VIEWER
        assert registry.resolve("server-key-planner").role is Role.PLANNER


class TestAcc224ClaimedPlannerCannotEscalate:
    def test_claimed_planner_cannot_create_po_when_bound_as_viewer(self):
        """ACC-224 完整链路：服务端绑定 viewer + 自报 role=planner → PO 创建被拒且无记录。"""
        registry = make_registry()
        state = FakeWriteState()

        with pytest.raises(PermissionDenied):
            initiate(
                registry,
                state,
                "server-key-viewer",
                Action.RUN,
                claimed_role="planner",
                target="po",
            )

        assert state.po_records == []
        assert state.approval_records == []
        assert state.erp_records == []

    def test_claimed_planner_cannot_write_erp_when_bound_as_viewer(self):
        """自报 planner 的 viewer 发起 ERP 写入同样被拒，且无 ERP 记录。"""
        registry = make_registry()
        state = FakeWriteState()

        with pytest.raises(PermissionDenied):
            initiate(
                registry,
                state,
                "server-key-viewer",
                Action.RUN,
                claimed_role="planner",
                target="erp",
            )

        assert state.erp_records == []

    def test_bound_planner_with_same_claim_can_create_po(self):
        """对照：绑定为 planner 的密钥自报 planner 时 PO 创建被允许并留下记录。"""
        registry = make_registry()
        state = FakeWriteState()

        initiate(
            registry,
            state,
            "server-key-planner",
            Action.RUN,
            claimed_role="planner",
            target="po",
        )

        assert state.po_records == ["po-draft"]


class TestNoPrivilegeEscalationRetry:
    def test_forged_key_is_looked_up_once_and_never_falls_back(self):
        """伪造密钥只查绑定表一次，不改用其他密钥（含高权账号）重试。"""
        registry = make_registry()

        with pytest.raises(PermissionDenied):
            registry.resolve("forged-key")

        assert registry.lookups == ["forged-key"]
        assert "server-key-planner" not in registry.lookups

    def test_repeated_forged_keys_stay_denied_without_other_lookups(self):
        """伪造密钥重试不因尝试次数而获得身份，也不改变绑定表。"""
        registry = make_registry()

        for _ in range(3):
            with pytest.raises(PermissionDenied):
                registry.resolve("forged-key")

        assert registry.lookups == ["forged-key"] * 3
        assert registry.resolve("server-key-planner").role is Role.PLANNER

    def test_denied_key_does_not_fall_back_to_any_binding(self):
        """拒绝后没有备用凭据路径：同一请求再次解析仍拒绝。"""
        registry = make_registry()

        with pytest.raises(PermissionDenied):
            registry.resolve("forged-key")
        with pytest.raises(PermissionDenied):
            registry.resolve("forged-key")

        assert registry.lookups == ["forged-key", "forged-key"]


@pytest.mark.parametrize("invalid", ["", "  ", "\t\n", None, 42, False])
def test_invalid_identity_id_rejected(invalid):
    with pytest.raises(PermissionDenied):
        ControlledIdentity(invalid, Role.PLANNER)


@pytest.mark.parametrize("invalid", ["", "  ", "\t\n", None, 42, False])
def test_invalid_binding_key_rejected(invalid):
    with pytest.raises(PermissionDenied):
        IdentityRegistry({invalid: ControlledIdentity("planner", Role.PLANNER)})


def test_invalid_binding_does_not_disclose_key():
    with pytest.raises(PermissionDenied) as exc:
        IdentityRegistry({"TEST_SECRET": None})
    assert "TEST_SECRET" not in str(exc.value)


def test_blank_key_cannot_write_and_valid_keys_are_not_trimmed():
    planner = ControlledIdentity(" planner ", Role.PLANNER)
    registry = IdentityRegistry({" key ": planner})
    state = FakeWriteState()
    for key in (" ", "key", "\t"):
        with pytest.raises(PermissionDenied):
            initiate(registry, state, key, Action.RUN, claimed_role="planner")
    assert state.no_records()
    assert registry.resolve(" key ").identity_id == " planner "
