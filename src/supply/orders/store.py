"""支持按采购意图释放的草稿存储（T-308，Q-053）。

在 T-302 的 ``DraftStore`` 去重语义之上仅补一项受控能力：当采购单被驳回或
取消且确认无有效 PO 与在途写入时，释放该 SKU、观察日与补货范围的「有效采购
意图」占用，允许计划员换新幂等键重提。

释放只移除意图占用索引，**保留**幂等键到原草稿、草稿编号的绑定：
- 旧幂等键重放仍返回原草稿，不重建；
- 新幂等键可创建一份新的草稿（编号继续递增）；
- 释放调用必须显式指明草稿编号 ``draft_id``，省略或空白一律拒绝并可读说明；
  仅当当前占用意图的草稿正是该编号时才释放，避免过时的释放调用误删后来新
  草稿的占用；
- 绑定采购单服务的释放守卫后，若同意图仍有有效/已确认/已写 ERP 的采购单或
  在途写入，释放被拒绝；守卫只能绑定一次，不得由第二个服务接管；
- 其余去重、权限、并发语义完全复用 T-302，不改变其对外行为。

接入约束：调用方应通过 ``OrderService.release_intent`` 释放采购意图；公开
``service.drafts`` 只用于只读查询，不得借此绕过采购单状态校验直接释放意图。
"""

from __future__ import annotations

from collections.abc import Callable

from supply.dedup import Draft, DraftStore

from .models import OrderInputError

__all__ = ["ReleasableDraftStore"]

ReleaseGuard = Callable[..., None]


class ReleasableDraftStore(DraftStore):
    """带采购意图释放能力的草稿存储（仅 T-308 采购单流程使用）。"""

    def __init__(
        self,
        lock: object = None,
        *,
        erp_registry: object = None,
        release_guard: ReleaseGuard | None = None,
    ) -> None:
        super().__init__(lock=lock, erp_registry=erp_registry)
        if release_guard is not None and not callable(release_guard):
            raise OrderInputError("草稿释放守卫必须是可调用对象，拒绝创建草稿存储")
        self._release_guard: ReleaseGuard | None = release_guard

    def bind_release_guard(self, guard: ReleaseGuard) -> None:
        """绑定采购单服务的释放守卫；只允许绑定一次。"""
        if not callable(guard):
            raise OrderInputError("草稿释放守卫必须是可调用对象，拒绝绑定")
        if self._release_guard is not None:
            raise OrderInputError(
                "草稿存储已绑定采购单释放守卫，禁止重复绑定或由第二个服务接管"
            )
        self._release_guard = guard

    def release_intent(
        self,
        *,
        sku: object,
        observation_date: object,
        scope: object,
        draft_id: object = None,
    ) -> Draft | None:
        """释放指定 SKU、观察日与范围的意图占用，返回被释放的草稿。

        必须显式提供非空草稿编号 ``draft_id``；缺失、非文本或空白直接拒绝并
        给出可读原因。仅当当前占用草稿编号一致才释放；意图未占用、已由其他
        草稿占用或已释放时返回 ``None``。原幂等键绑定与草稿历史保留（Q-053）。
        """
        if not isinstance(draft_id, str) or not draft_id.strip():
            raise OrderInputError(
                "释放采购意图必须指定草稿编号（draft_id），拒绝未指明草稿的释放"
            )
        with self._lock:
            intent = (sku, observation_date, scope)
            current = self._by_intent.get(intent)
            if current is None:
                return None
            if current.draft_id != draft_id:
                return None
            if self._release_guard is not None:
                self._release_guard(
                    sku=sku,
                    observation_date=observation_date,
                    scope=scope,
                    draft_id=draft_id,
                )
            return self._by_intent.pop(intent)
