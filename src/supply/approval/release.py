"""首版策略发布清单登记校验（T-307，Q-007、Q-054）。

Q-054：沿用 ``supply_route_v1.0``，前提是发布清单明确同时覆盖阈值与
审批矩阵；否则单独分配版本，未登记前禁止写入。T-306 的 ``POLICY_RELEASE``
同时登记了阈值、审批矩阵与固定半自动档，故默认发布清单登记该版本。
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from types import MappingProxyType

from supply.policy import (
    POLICY_RELEASE,
    POLICY_VERSION,
    ApprovalNode,
    PolicyOutcome,
    PolicyRelease,
    RiskLevel,
)

from .models import PolicyVersionError

#: 默认发布清单：T-306 的不可变策略发布同时登记阈值与审批矩阵。
DEFAULT_RELEASE_MANIFEST: Mapping[str, PolicyRelease] = MappingProxyType(
    {POLICY_VERSION: POLICY_RELEASE}
)


def _invalid_release_message(version: str) -> str:
    return f"发布清单未同时登记阈值与审批矩阵（策略版本 {version}），禁止写入"


def _release_is_complete(release: PolicyRelease) -> bool:
    thresholds = release.thresholds_cny
    if (
        not isinstance(thresholds, tuple)
        or len(thresholds) != 2
        or not all(
            isinstance(value, Decimal) and value.is_finite() for value in thresholds
        )
    ):
        return False

    matrix = release.write_approvals
    if not isinstance(matrix, Mapping):
        return False
    for level in RiskLevel:
        if level not in matrix:
            return False
        entry = matrix[level]
        if not isinstance(entry, tuple) or len(entry) != 2:
            return False
        outcome, chain = entry
        if outcome not in (PolicyOutcome.APPROVAL, PolicyOutcome.MULTI_APPROVAL):
            return False
        if (
            not isinstance(chain, tuple)
            or not chain
            or not all(isinstance(node, ApprovalNode) for node in chain)
        ):
            return False
        if outcome is PolicyOutcome.APPROVAL and len(chain) != 1:
            return False
        if outcome is PolicyOutcome.MULTI_APPROVAL and len(chain) < 2:
            return False
    return True


def require_registered_release(
    policy_version: object,
    releases: Mapping[str, object],
    *,
    action_label: str = "写入",
) -> str:
    """返回可写入的生效策略版本；缺失、未登记或不完整时抛 PolicyVersionError。

    - 未配置或空白：提示缺少策略版本，拒绝写入。
    - 版本不在发布清单：提示未登记，拒绝写入。
    - 清单登记的发布缺少阈值或审批矩阵（含仅登记其一）：拒绝写入。
    """
    if not isinstance(policy_version, str) or not policy_version.strip():
        raise PolicyVersionError(
            f"缺少策略版本：未配置生效的策略版本，{action_label}被拒绝，未记入账本"
        )
    version = policy_version
    release = releases.get(version) if isinstance(releases, Mapping) else None
    if release is None:
        raise PolicyVersionError(
            f"策略版本 {version} 未在发布清单登记，禁止写入"
        )
    if not isinstance(release, PolicyRelease):
        raise PolicyVersionError(
            f"策略版本 {version} 未在发布清单有效登记，禁止写入"
        )
    if release.version != version:
        raise PolicyVersionError(
            f"发布清单登记的策略版本 {release.version} 与配置版本 {version} 不一致，禁止写入"
        )
    if not _release_is_complete(release):
        raise PolicyVersionError(_invalid_release_message(version))
    if version == POLICY_VERSION and release != POLICY_RELEASE:
        raise PolicyVersionError("发布清单内容与已登记的不可变策略版本不一致，禁止写入")
    return version
