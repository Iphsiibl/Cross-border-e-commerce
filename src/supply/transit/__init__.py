"""核算有效在途数量（T-310，FR-021）。

在途货件按货件号去重、只抵扣已确认且预计可售日不晚于目标到仓日的数量，
得到有效在途：
- 输入为货件明细列表（shipment_id、sku、scope、qty、eta_available、confirmed）
  与目标到仓日；qty 语义为同一 SKU、同一补货范围内尚未计入现货的剩余数量。
  〔§8.2.3.2 L1188、§14.1.2 L3132、FR-021 rules〕
- 仅使用同 SKU、同补货范围且尚未计入现货的剩余数量，按货件号去重。
  重复编号数量、确认状态或预计可售日冲突时停止并说明；仅有在途汇总缺乏货件明细时
  不得直接抵扣，也不得当作已核实的空列表。〔FR-021 rules、L1196、ACC-233〕
- 仅抵扣已确认（confirmed=true）的货件。〔L1197〕
- 仅抵扣预计可售日不晚于目标到仓日的货件；可售日等于目标到仓日仍计入。〔L1198、Q-025〕
- 在途列表为空时有效在途为 0。输出为有效在途数量（整数件）。〔FR-021 异常与边界〕
- 目标到仓日由上游按观察日加交期计算后传入，本模块不做日期推导。〔Q-025（D-003）〕
- 口径采用 FR-021 的 V1.0 离线验收基线（ACC-207～208、232～233）。〔Q-042（D-005）〕
- 只读计算，无副作用，可并发重入。〔FR-021 并发与副作用〕
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

__all__ = [
    "Shipment",
    "ShipmentConflictError",
    "TransitError",
    "TransitInputError",
    "compute_effective_transit",
]


class TransitError(Exception):
    """有效在途核算的业务错误基类（FR-021）。"""


class TransitInputError(TransitError):
    """在途输入缺乏货件明细或字段非法（FR-021：仅有汇总不得抵扣）。"""


class ShipmentConflictError(TransitError):
    """同一货件号的数量、确认状态或预计可售日冲突（FR-021：停止并说明）。"""


def _require_identifier(field: str, value: object) -> None:
    """只检查是否有非空白内容，匹配与去重仍使用原值。"""
    if not isinstance(value, str) or not value.strip():
        raise TransitInputError(f"{field} 必须是非空白文本")


@dataclass(frozen=True)
class Shipment:
    """一条在途货件明细（§14.1.2 L3132：shipment_id、qty、eta_available、confirmed）。

    额外携带 ``sku`` 与 ``scope``（补货范围），用于同 SKU、同补货范围过滤
    （FR-021 rules）。``qty`` 为该货件尚未计入现货的剩余数量。
    """

    shipment_id: str
    sku: str
    scope: str
    qty: int
    eta_available: date
    confirmed: bool

    def __post_init__(self) -> None:
        _require_identifier("shipment_id", self.shipment_id)
        _require_identifier("sku", self.sku)
        _require_identifier("scope", self.scope)
        if isinstance(self.qty, bool) or not isinstance(self.qty, int) or self.qty < 0:
            raise TransitInputError(
                "货件 qty 必须是非负整数"
            )
        # datetime 是 date 的子类，但与 date 比较会抛 TypeError，明确拒绝。
        if not isinstance(self.eta_available, date) or isinstance(self.eta_available, datetime):
            raise TransitInputError(
                "货件 eta_available 必须是 date"
            )
        if not isinstance(self.confirmed, bool):
            raise TransitInputError(
                "货件 confirmed 必须是布尔值"
            )


def compute_effective_transit(
    shipments: list[Shipment] | tuple[Shipment, ...] | None,
    target_date: date,
    *,
    sku: str,
    scope: str,
) -> int:
    """按 FR-021 核算同 SKU、同补货范围内的有效在途数量。

    - ``shipments`` 必须是货件明细列表；``None``、汇总字典或纯数字都缺乏
      货件明细，抛 :class:`TransitInputError`，不得当作已核实的空列表，也
      不得直接抵扣（L1196、ACC-233）。空列表是合法输入，返回 0。
    - ``target_date`` 为上游计算好的目标到仓日（观察日加交期，Q-025），
      必须是 :class:`datetime.date`。
    - 仅统计 ``sku`` 与 ``scope`` 都匹配的货件；其他 SKU 与其他补货范围
      不抵扣（ACC-233）。
    - 同 SKU、同补货范围内按货件号去重：重复编号的数量、确认状态或预计可售日
      不一致时抛 :class:`ShipmentConflictError` 并说明冲突字段（FR-021、Q-043）。
      完全相同的重复行只计一次。
    - 仅累计 ``confirmed=True`` 且 ``eta_available <= target_date`` 的货件
      数量；等日计入（L1197-1198、ACC-208）。
    - 只读计算，不修改输入，可并发重入（FR-021 并发与副作用）。
    """
    _require_identifier("sku", sku)
    _require_identifier("scope", scope)
    if not isinstance(target_date, date) or isinstance(target_date, datetime):
        raise TransitInputError(
            "目标到仓日必须是 date"
        )
    if shipments is None or not isinstance(shipments, (list, tuple)):
        raise TransitInputError(
            "在途数据必须是货件明细列表；仅有在途汇总而缺乏货件明细时"
            "不得抵扣，也不得当作已核实的空列表（FR-021 L1196、ACC-233）"
        )
    for row in shipments:
        if not isinstance(row, Shipment):
            raise TransitInputError(
                "在途列表元素必须是 Shipment 明细"
            )

    # 仅使用同 SKU、同补货范围的剩余数量（FR-021 rules）。
    usable = [row for row in shipments if row.sku == sku and row.scope == scope]

    # 按货件号分组校验：重复编号数量、确认状态或预计可售日冲突时停止并说明（FR-021、Q-043）。
    seen: dict[str, Shipment] = {}
    for index, row in enumerate(usable, start=1):
        first = seen.get(row.shipment_id)
        if first is None:
            seen[row.shipment_id] = row
            continue
        diffs: list[str] = []
        if first.qty != row.qty:
            diffs.append(f"数量 {first.qty} 与 {row.qty} 不一致")
        if first.confirmed != row.confirmed:
            diffs.append(f"确认状态 {first.confirmed} 与 {row.confirmed} 不一致")
        if first.eta_available != row.eta_available:
            earlier, later = sorted((first.eta_available, row.eta_available))
            diffs.append(f"预计可售日 {earlier} 与 {later} 不一致")
        if diffs:
            # 只在诊断中回显短的字母前缀加数字编号。其他编号仍按原值去重。
            label = row.shipment_id
            if not re.fullmatch(r"[A-Za-z]{0,8}-?[0-9]{1,16}", label):
                label = f"（已隐藏，当前范围第 {index} 条）"
            raise ShipmentConflictError(
                f"货件号 {label} 存在冲突：{'；'.join(diffs)}"
                "（FR-021：重复编号冲突，停止计算）"
            )

    # 去重后仅累计已确认且预计可售日不晚于目标到仓日的数量（L1197-1198）。
    return sum(
        row.qty
        for row in seen.values()
        if row.confirmed and row.eta_available <= target_date
    )
