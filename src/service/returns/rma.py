"""RMA 五阶段状态、关联关系与退款／库存回补分离记录（FR-073 / ACC-501、502）。

只读纯函数：不修改输入，不产生外部写入，可并发重入。
"""

from __future__ import annotations

from finance.precision import money_result

from .models import (
    RMA_STAGES,
    RmaConflictError,
    RmaInputError,
    RmaRecord,
    RmaRefundAction,
    RmaRestockAction,
    RmaStageStatus,
    RmaTrackingResult,
)


def track_rma(record: RmaRecord) -> RmaTrackingResult:
    """按 FR-073 输出 RMA 各阶段状态、关联关系与分离动作记录。

    - 五个阶段固定按申请、授权、收货、检验、处置顺序输出；阶段记录缺失时
      该阶段状态为空并说明，不推断已完成（C-04）。
    - 相同阶段完全一致的重复记录只计一次；状态冲突时停止并说明。
    - 通过 rma_id 关联 order_no、return_no 与 inspection_record；缺少检验记录
      时关联不完整并说明，不编造编号。
    - 退款记录与库存回补记录分别输出；缺记录时为空并说明，退款金额不折算为
      回补件数（ACC-502）。
    """
    if not isinstance(record, RmaRecord):
        raise RmaInputError("RMA 输入必须是 RmaRecord")

    stage_statuses: dict[str, str] = {}
    for stage_record in record.stages:
        existing = stage_statuses.get(stage_record.stage)
        if existing is None:
            stage_statuses[stage_record.stage] = stage_record.status
        elif existing != stage_record.status:
            raise RmaConflictError(
                f"{stage_record.stage}阶段存在冲突记录：状态分别为"
                f"「{existing}」与「{stage_record.status}」"
                "（FR-073：阶段记录冲突，停止处理）"
            )

    stages: list[RmaStageStatus] = []
    notes: list[str] = []
    for stage in RMA_STAGES:
        status = stage_statuses.get(stage)
        if status is None:
            note = f"缺少{stage}阶段记录，阶段状态为空，不推断已完成"
            stages.append(RmaStageStatus(stage=stage, status=None, note=note))
            notes.append(note)
        else:
            stages.append(RmaStageStatus(stage=stage, status=status, note=None))

    missing_links: list[str] = []
    if record.inspection_record is None:
        missing_links.append("inspection_record")
        notes.append(
            "缺少检验记录（inspection_record），无法关联检验记录，"
            "关联关系不完整"
        )
    link_complete = not missing_links

    refund: RmaRefundAction | None
    if record.refund is None:
        refund = None
        notes.append("缺少退款记录，退款金额为空")
    else:
        refund = RmaRefundAction(
            amount=record.refund.amount,
            currency=record.refund.currency,
            display=(
                f"{money_result(record.refund.amount).display} "
                f"{record.refund.currency}"
            ),
        )

    restock: RmaRestockAction | None
    if record.restock is None:
        restock = None
        notes.append("缺少库存回补记录，回补状态为空")
    else:
        quantity = record.restock.quantity
        restock = RmaRestockAction(
            action=record.restock.action,
            quantity=0 if quantity is None else quantity,
        )

    return RmaTrackingResult(
        rma_id=record.rma_id,
        order_no=record.order_no,
        return_no=record.return_no,
        inspection_record=record.inspection_record,
        link_complete=link_complete,
        missing_links=tuple(missing_links),
        stages=tuple(stages),
        refund=refund,
        restock=restock,
        notes=tuple(notes),
    )
