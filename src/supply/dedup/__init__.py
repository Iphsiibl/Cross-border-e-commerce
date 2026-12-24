"""按幂等键和补货意图去重草稿（T-302，FR-022）。

以幂等键防止并发或重复提交产生不同草稿，并保证同一 SKU、观察日与补货范围
只保留一个有效采购意图：
- 同一幂等键已存在草稿且数量与采购意图一致 → 返回已有草稿，不新建。
- 同一幂等键已存在草稿但数量或采购意图不一致 → 停止 idempotency_conflict，
  说明已有草稿编号与数量。〔FR-022 rules、§9.2.7 L2714、FR-020〕
- 不同幂等键对同一 SKU、观察日与补货范围重复提交 → 提示已有草稿且不新建，
  分批采购另行确认。〔Q-028（D-001）〕
- 幂等键为空时拒绝并提示补充，不自动生成，也不产生草稿。
- 幂等键贯穿草稿、PO 与 ERP 写入；草稿保存原幂等键供后续环节沿用。
  〔§13.1 L3071、C-07〕

并发与状态边界（ADR-0001、Q-027、Q-028）：
- 首版状态只在同一进程内存中保留，重启即丢失，不承诺跨重启去重。
- 草稿、幂等键与采购意图索引由短时写锁保护；锁内重新校验身份权限、输入、
  业务唯一性与幂等键，先构造完整草稿再一次性发布，失败或停止不留下半张单据。
- 提交校验 RUN 权限，查询和计数校验 READ 权限。每次操作都在锁内取业务与 ERP
  店仓授权的交集。〔Q-013、Q-038、FR-036〕

输入校验（FR-022 输入与异常边界）：
- 幂等键、SKU 与店仓标识保留原值精确比较。补货范围使用店铺标识或完整店仓组合。
- 建议补货数量必须是正整数；观察日必须是 date（不含 datetime）。
- 错误消息不回显幂等键、SKU、补货范围等原始业务标识，避免泄露敏感内容。
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from threading import Lock

from access.scope import (
    Action,
    ControlledIdentity,
    ErpRegistry,
    MissingErpMapping,
    PermissionDenied,
    authorize,
    effective_stores,
)
from access.scope.identity import StoreKey

__all__ = [
    "Draft",
    "DraftInputError",
    "DraftStore",
    "SubmitResult",
    "SubmitStatus",
]


class DraftInputError(Exception):
    """草稿输入非法或幂等键为空（FR-022：拒绝并提示补充，不自动生成）。"""


class SubmitStatus(StrEnum):
    """一次草稿提交的结果类别。"""

    CREATED = "created"
    """新建草稿。"""

    EXISTING = "existing"
    """同键同量（且同采购意图）重复提交，返回已有草稿。"""

    STOPPED = "stopped"
    """业务停止，如 idempotency_conflict；不产生写入。"""

    DUPLICATE_INTENT = "duplicate_intent"
    """异键同意图重复提交，提示已有草稿，不新建。"""


@dataclass(frozen=True)
class Draft:
    """一份补货采购草稿（FR-022 输入与输出）。"""

    draft_id: str
    idempotency_key: str
    sku: str
    observation_date: date
    scope: StoreKey
    quantity: int


@dataclass(frozen=True)
class SubmitResult:
    """一次草稿提交的结果：状态、关联草稿、停止原因与可读提示。"""

    status: SubmitStatus
    draft: Draft | None = None
    stop_reason: str | None = None
    message: str | None = None


def _require_text(field: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DraftInputError(f"{field} 必须是非空白文本")
    return value


def _require_idempotency_key(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DraftInputError("幂等键必须是非空白文本，请补充幂等键（不会自动生成）")
    return value


def _require_scope(value: object) -> StoreKey:
    if isinstance(value, tuple) and len(value) == 2:
        return (_require_text("scope 店铺", value[0]), _require_text("scope 仓库", value[1]))
    return _require_text("scope", value)


def _require_quantity(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DraftInputError("建议补货数量 quantity 必须是正整数")
    return value


def _require_observation_date(value: object) -> date:
    # datetime 是 date 的子类，但表示时间点而不是观察日，明确拒绝。
    if not isinstance(value, date) or isinstance(value, datetime):
        raise DraftInputError("观察日 observation_date 必须是 date")
    return value


class DraftStore:
    """单进程内存中的草稿去重存储（ADR-0001、FR-022）。

    ``lock`` 可传入共享写锁，使草稿与后续 PO、审批、模拟 ERP 和账本共用同一个
    短时写锁；省略时使用独立写锁。所有状态变更和查询都在锁内完成。
    """

    def __init__(
        self,
        lock: AbstractContextManager[object] | None = None,
        *,
        erp_registry: ErpRegistry | None = None,
    ) -> None:
        self._lock = lock if lock is not None else Lock()
        self._erp_registry = erp_registry if erp_registry is not None else ErpRegistry({})
        self._by_key: dict[str, Draft] = {}
        self._by_intent: dict[tuple[str, date, StoreKey], Draft] = {}
        self._by_id: dict[str, Draft] = {}
        self._next_number = 1

    def _allowed_scopes(self, identity: ControlledIdentity) -> frozenset[StoreKey]:
        try:
            authorization = self._erp_registry.authorization_for(identity)
        except MissingErpMapping:
            raise MissingErpMapping("缺少 ERP 店仓授权映射，操作被拒绝") from None
        return effective_stores(identity, authorization)

    def count(self, *, identity: ControlledIdentity | None = None) -> int:
        """统计当前身份可读的草稿数量。"""
        with self._lock:
            authorize(identity, Action.READ)
            assert identity is not None
            allowed = self._allowed_scopes(identity)
            return sum(draft.scope in allowed for draft in self._by_id.values())

    def get(self, draft_id: str, *, identity: ControlledIdentity | None = None) -> Draft | None:
        """按编号查询当前身份可读的草稿。"""
        with self._lock:
            authorize(identity, Action.READ)
            assert identity is not None
            allowed = self._allowed_scopes(identity)
            draft = self._by_id.get(draft_id) if isinstance(draft_id, str) else None
            return draft if draft is not None and draft.scope in allowed else None

    def submit(
        self,
        identity: ControlledIdentity | None,
        *,
        idempotency_key: object,
        quantity: object,
        sku: object,
        observation_date: object,
        scope: object,
    ) -> SubmitResult:
        """提交一份补货草稿请求并按 FR-022 去重。

        - 先校验 RUN 权限，再校验输入及店仓授权，最后查询幂等状态。
        - 同键同量同意图返回 :attr:`SubmitStatus.EXISTING` 与已有草稿。
        - 同键异量或同键异意图返回 :attr:`SubmitStatus.STOPPED`，
          ``stop_reason`` 为 ``idempotency_conflict``。
        - 异键同意图返回 :attr:`SubmitStatus.DUPLICATE_INTENT` 与已有草稿，
          不新建，提示另行确认分批采购。
        - 输入非法或幂等键为空抛 :class:`DraftInputError`，不产生写入。
        """
        with self._lock:
            authorize(identity, Action.RUN)
            key = _require_idempotency_key(idempotency_key)
            sku_text = _require_text("sku", sku)
            scope_key = _require_scope(scope)
            observed = _require_observation_date(observation_date)
            qty = _require_quantity(quantity)
            assert identity is not None
            allowed = self._allowed_scopes(identity)
            if scope_key not in allowed:
                raise PermissionDenied("没有该店仓的草稿操作权限")

            existing = self._by_key.get(key)
            if existing is not None:
                if existing.scope not in allowed:
                    raise PermissionDenied("没有该店仓的草稿操作权限")
                if (
                    existing.quantity != qty
                    or existing.sku != sku_text
                    or existing.observation_date != observed
                    or existing.scope != scope_key
                ):
                    if existing.quantity != qty:
                        message = (
                            f"同一幂等键已存在草稿 {existing.draft_id}"
                            f"（数量 {existing.quantity}），本次数量 {qty} 不一致，"
                            "停止创建（idempotency_conflict）"
                        )
                    else:
                        message = (
                            f"同一幂等键已存在草稿 {existing.draft_id}，"
                            "但 SKU、观察日或补货范围不一致，"
                            "停止创建（idempotency_conflict）"
                        )
                    return SubmitResult(
                        status=SubmitStatus.STOPPED,
                        draft=None,
                        stop_reason="idempotency_conflict",
                        message=message,
                    )
                return SubmitResult(status=SubmitStatus.EXISTING, draft=existing)

            intent = (sku_text, observed, scope_key)
            existing_intent = self._by_intent.get(intent)
            if existing_intent is not None:
                message = (
                    f"已有草稿 {existing_intent.draft_id}"
                    f"（数量 {existing_intent.quantity}）；同一 SKU、观察日与"
                    "补货范围只保留一个有效采购意图，如需分批采购请另行确认"
                )
                return SubmitResult(
                    status=SubmitStatus.DUPLICATE_INTENT,
                    draft=existing_intent,
                    message=message,
                )

            draft = Draft(
                draft_id=f"D{self._next_number}",
                idempotency_key=key,
                sku=sku_text,
                observation_date=observed,
                scope=scope_key,
                quantity=qty,
            )
            self._next_number += 1
            self._by_key[key] = draft
            self._by_intent[intent] = draft
            self._by_id[draft.draft_id] = draft
            return SubmitResult(status=SubmitStatus.CREATED, draft=draft)
