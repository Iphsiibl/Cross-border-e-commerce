"""ACC-017：planner、buyer、viewer 权限隔离，被拒操作无 PO、审批或 ERP 记录。

审批按节点授权，业务角色不自动获得审批权（Q-014）。
每次受保护操作重新校验：先解析身份、再授权、最后才允许写入；判定结果不被
缓存，可用绑定表查询记录与逐次判定结果断言。
"""

import pytest

from src.access.scope import (
    Action,
    ControlledIdentity,
    IdentityRegistry,
    PermissionDenied,
    Role,
    authorize,
)

from support import CountingIdentityRegistry, FakeWriteState, initiate

SERVER_KEYS = {
    "key-planner": ControlledIdentity(
        identity_id="id-planner",
        role=Role.PLANNER,
        stores=frozenset({"STORE-A"}),
    ),
    "key-buyer": ControlledIdentity(
        identity_id="id-buyer",
        role=Role.BUYER,
        stores=frozenset({"STORE-A"}),
    ),
    "key-viewer": ControlledIdentity(
        identity_id="id-viewer",
        role=Role.VIEWER,
        stores=frozenset({"STORE-A"}),
    ),
}


class TestAcc017PermissionIsolation:
    def test_viewer_po_creation_is_denied_without_records(self):
        registry = IdentityRegistry(SERVER_KEYS)
        state = FakeWriteState()

        with pytest.raises(PermissionDenied):
            initiate(registry, state, "key-viewer", Action.RUN)

        assert state.po_records == []
        assert state.approval_records == []
        assert state.erp_records == []

    def test_buyer_approval_is_denied_without_records(self):
        registry = IdentityRegistry(SERVER_KEYS)
        state = FakeWriteState()

        with pytest.raises(PermissionDenied):
            initiate(
                registry,
                state,
                "key-buyer",
                Action.APPROVE,
                target="approval",
                approval_node="purchase_manager",
            )

        assert state.po_records == []
        assert state.approval_records == []
        assert state.erp_records == []

    def test_missing_credential_erp_write_is_denied_without_any_record(self):
        """无身份凭据发起 ERP 写入：解析阶段即拒绝，三类记录都不产生。"""
        registry = IdentityRegistry(SERVER_KEYS)
        state = FakeWriteState()

        with pytest.raises(PermissionDenied):
            initiate(registry, state, None, Action.RUN, target="erp")

        assert state.po_records == []
        assert state.approval_records == []
        assert state.erp_records == []

    def test_planner_po_creation_is_allowed(self):
        registry = IdentityRegistry(SERVER_KEYS)
        state = FakeWriteState()

        initiate(registry, state, "key-planner", Action.RUN)

        assert len(state.po_records) == 1
        assert state.approval_records == []
        assert state.erp_records == []

    def test_allowed_erp_write_leaves_an_erp_record(self):
        """对照：授权通过时 ERP 写入必须留下记录。

        没有这条对照，上面的「无 ERP 记录」断言可能恒真而失去意义。
        """
        registry = IdentityRegistry(SERVER_KEYS)
        state = FakeWriteState()

        initiate(registry, state, "key-planner", Action.RUN, target="erp")

        assert state.erp_records == ["erp-write"]
        assert state.po_records == []


class TestRoleActionMatrix:
    """原文 FR-036 与 §12.2 的角色-操作矩阵（resume 权限随 FR-035 批次另评）。"""

    @pytest.mark.parametrize(
        ("role", "action", "allowed"),
        [
            (Role.PLANNER, Action.READ, True),
            (Role.PLANNER, Action.RUN, True),
            (Role.PLANNER, Action.APPROVE, False),
            (Role.BUYER, Action.READ, True),
            (Role.BUYER, Action.RUN, True),
            (Role.BUYER, Action.APPROVE, False),
            (Role.VIEWER, Action.READ, True),
            (Role.VIEWER, Action.RUN, False),
            (Role.VIEWER, Action.APPROVE, False),
        ],
    )
    def test_matrix(self, role, action, allowed):
        identity = ControlledIdentity(
            f"id-{role.value}", role, frozenset({"STORE-A"})
        )

        if allowed:
            authorize(identity, action)  # 不抛即允许。
        else:
            with pytest.raises(PermissionDenied):
                authorize(identity, action)

    def test_planner_and_buyer_are_currently_identical(self):
        """resume 权限尚未实现：planner 与 buyer 在授权上完全相同。"""
        planner = ControlledIdentity(
            "id-planner", Role.PLANNER, frozenset({"STORE-A"})
        )
        buyer = ControlledIdentity(
            "id-buyer", Role.BUYER, frozenset({"STORE-A"})
        )

        for action in (Action.READ, Action.RUN, Action.APPROVE):
            planner_denied = False
            buyer_denied = False
            try:
                authorize(planner, action)
            except PermissionDenied:
                planner_denied = True
            try:
                authorize(buyer, action)
            except PermissionDenied:
                buyer_denied = True

            assert planner_denied == buyer_denied


class TestEveryOperationIsRechecked:
    def test_each_protected_operation_resolves_its_own_identity(self):
        """每个受保护操作各自解析身份并重新判定，不复用上次结果。"""
        registry = CountingIdentityRegistry(SERVER_KEYS)
        state = FakeWriteState()

        initiate(registry, state, "key-planner", Action.RUN)
        with pytest.raises(PermissionDenied):
            initiate(registry, state, "key-viewer", Action.RUN)
        initiate(registry, state, "key-buyer", Action.RUN)

        assert registry.lookups == ["key-planner", "key-viewer", "key-buyer"]
        assert state.po_records == ["po-draft", "po-draft"]

    def test_decision_follows_current_arguments_not_remembered_state(self):
        """判定只依据本次实参：同一 identity_id 的不同角色分别放行或拒绝。"""
        viewer = ControlledIdentity(
            "id-same", Role.VIEWER, frozenset({"STORE-A"})
        )
        planner = ControlledIdentity(
            "id-same", Role.PLANNER, frozenset({"STORE-A"})
        )

        with pytest.raises(PermissionDenied):
            authorize(viewer, Action.RUN)
        authorize(planner, Action.RUN)
        with pytest.raises(PermissionDenied):
            authorize(viewer, Action.RUN)

    def test_approval_grant_is_read_on_every_call(self):
        """节点授权每次重新读取：同一 identity_id 的有无授权分别放行与拒绝。"""
        granted = ControlledIdentity(
            "id-same",
            Role.BUYER,
            frozenset({"STORE-A"}),
            approver_nodes=frozenset({"purchase_manager"}),
        )
        not_granted = ControlledIdentity(
            "id-same", Role.BUYER, frozenset({"STORE-A"})
        )

        authorize(granted, Action.APPROVE, approval_node="purchase_manager")
        with pytest.raises(PermissionDenied):
            authorize(not_granted, Action.APPROVE, approval_node="purchase_manager")
        authorize(granted, Action.APPROVE, approval_node="purchase_manager")


class TestApprovalNodeGrant:
    def test_granted_identity_can_approve_its_node(self):
        """审批按节点授权：持有节点授权即可审批该节点，与业务角色无关。"""
        identity = ControlledIdentity(
            "id-buyer-approver",
            Role.BUYER,
            frozenset({"STORE-A"}),
            approver_nodes=frozenset({"purchase_manager"}),
        )

        authorize(identity, Action.APPROVE, approval_node="purchase_manager")

    def test_business_role_without_grant_cannot_approve(self):
        """业务角色不自动获得审批权。"""
        identity = ControlledIdentity(
            "id-planner", Role.PLANNER, frozenset({"STORE-A"})
        )

        with pytest.raises(PermissionDenied):
            authorize(identity, Action.APPROVE, approval_node="purchase_manager")

    def test_node_grant_does_not_transfer_between_nodes(self):
        identity = ControlledIdentity(
            "id-buyer-approver",
            Role.BUYER,
            frozenset({"STORE-A"}),
            approver_nodes=frozenset({"purchase_manager"}),
        )

        with pytest.raises(PermissionDenied):
            authorize(identity, Action.APPROVE, approval_node="finance_review")

    def test_approve_without_node_argument_is_denied(self):
        identity = ControlledIdentity(
            "id-buyer-approver",
            Role.BUYER,
            frozenset({"STORE-A"}),
            approver_nodes=frozenset({"purchase_manager"}),
        )

        with pytest.raises(PermissionDenied):
            authorize(identity, Action.APPROVE)
