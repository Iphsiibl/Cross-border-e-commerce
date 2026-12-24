"""finance.differences —— 可回溯的有序差异表（FR-049 / FR-050 / T-105）。

- 消费 T-104 的对账结果与固定快照，只列非零差额（含双零记录不生成差异项，Q-077）；
- 每条差异含原单号、原记录 ID、预期、实际、差额、单位、费率版本、证据来源、
  已证实原因、待验证假设与下一步取证（FR-049、§14.1.3）；证据来源由可回溯的
  原记录键与费率来源字段构成，不接受纯语言解释作为证据；
- 缺适用费率版本沿用 T-104 的「待核对」标记，`confirmed_cause` 为空，
  不输出「平台多收费」结论；只有财务确认（`confirmed_by`）后才填写已证实原因；
- 缺商品成本等经济明细的订单标注「缺明细」，输出缺明细数量与需要补齐的订单范围，
  不按 0 计算利润（ACC-041、§9.3.6）；
- 排序依次按金额影响降序、证据完整度降序、解决期限升序，三者相同保持原记录顺序；
  模型置信度不参与排序，无依据置信度标注「置信度无依据，不参与排序」（FR-050）；
- CLI 输出含记录键与查询参数，并可通过 `--lookup --order-no --record-id`
  按原单号与原记录 ID 回溯原始订单明细与结算明细（ACC-316）；
- 只读纯函数，无共享可变状态。金额遵循 ADR-0002：裸 int 按分币整数、文本与
  Decimal 按主单位，拒绝浮点。元数据证据完整度采用 0～100 的整数分值，缺省按
  原记录可回溯（50）、适用费率版本（25）、费率依据（25）计分，缺明细时上限 25；
  这是规格未给定量表时的实现假设，待用户确认。
"""

from .model import (
    MISSING_DETAIL_MARK,
    MISSING_DETAIL_TABLE_NOTE,
    PENDING_REVIEW_MARK,
    UNGROUNDED_CONFIDENCE_MARK,
    DifferenceEntry,
    DifferenceMetadata,
    DifferenceTable,
    EvidenceSource,
    SourceRecordTrace,
)
from .table import build_difference_table
from .trace import lookup_source_records

__all__ = [
    "MISSING_DETAIL_MARK",
    "MISSING_DETAIL_TABLE_NOTE",
    "PENDING_REVIEW_MARK",
    "UNGROUNDED_CONFIDENCE_MARK",
    "DifferenceEntry",
    "DifferenceMetadata",
    "DifferenceTable",
    "EvidenceSource",
    "SourceRecordTrace",
    "build_difference_table",
    "lookup_source_records",
]
