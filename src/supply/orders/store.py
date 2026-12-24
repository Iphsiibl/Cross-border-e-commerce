"""支持按采购意图释放的草稿存储（T-308，Q-053）。

在 T-302 的 ``DraftStore`` 去重语义之上仅补一项受控能力：当采购单被驳回或
取消且确认无有效 PO 与在途写入时，释放该 SKU、观察日与补货范围的「有效采购
意图」占用，允许计划员换新幂等键重提。

释放只移除意图占用索引，**保留**幂等键到原草稿、草稿编号的绑定：
- 旧幂等键重放仍返回原草稿，不重建；
- 新幂等键可创建一份新的草稿（编号继续递增）；
- 仅当当前占用意图的草稿正是发起释放的采购单对应草稿时才释放，避免过时的
  释放调用误删后来新草稿的占用；
- 其余去重、权限、并发语义完全复用 T-302，不改变其对外行为。
"""

from __future__ import annotations

from supply.dedup import Draft, DraftStore

__all__ = ["ReleasableDraftStore"]


class ReleasableDraftStore(DraftStore):
    """带采购意图释放能力的草稿存储（仅 T-308 采购单流程使用）。"""

    def release_intent(
        self,
        *,
        sku: object,
        observation_date: object,
        scope: object,
        draft_id: object = None,
    ) -> Draft | None:
        """释放指定 SKU、观察日与范围的意图占用，返回被释放的草稿。

        指定 ``draft_id`` 时仅当当前占用草稿编号一致才释放；意图未占用、已由
        其他草稿占用或已释放时返回 ``None``。原幂等键绑定与草稿历史保留（Q-053）。
        """
        with self._lock:
            intent = (sku, observation_date, scope)
            current = self._by_intent.get(intent)
            if current is None:
                return None
            if draft_id is not None and current.draft_id != draft_id:
                return None
            return self._by_intent.pop(intent)
