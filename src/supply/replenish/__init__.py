"""计算补货量并核对 ERP 建议（T-305，FR-019、FR-021、FR-023）。

在已通过身份与店仓校验的受控上下文中，按 V1.0 离线口径做纯确定性计算：
- 从 3、7、14、30、60、90 天候选中按最长优先选取日期连续、销量非负、
  取消量可核实且不超过销量、全窗确认无促销的自然销售窗口；促销未知或取消
  未知的窗口整窗排除，回退至较短窗口，全部不可核实时按 missing_sales 停止。
  〔FR-019、Q-025、Q-042、ACC-226、ACC-227〕
- 本地库存优先取已验证来源（sc_quantity_local_valid、product_valid_num、
  按批次汇总的 stock/balances.available），多来源一致只计一次，冲突无法解释
  即停止；共享库存按池只计一次，父子/ASIN 行不叠加，未分配或扣减关系不明
  即停止；fba 只取 afn_fulfillable_quantity，预留、不可用、待调仓、待检只
  列示不抵扣。〔FR-019、ACC-228、ACC-229〕
- 目标到仓日 = 观察日 + 交期天数；目标库存 = 日均销量 ×（交期 + 安全天数）；
  有效在途复用 T-310（FR-021）；净缺口 = max(0, 目标库存 − 现存 − FBA −
  有效在途)；净缺口为零时建议量为零，正缺口才按 max(净缺口, MOQ) 向箱规
  向上取整；货值 = 建议补货量 × unit_cost（CNY 原值）。〔FR-019、Q-025〕
- 停止条件复用 T-303：6 类停止原因及固定排序、可读提示，超预算不自动减量；
  审批路由复用 T-304：按 CNY 原值分档输出 auto / approval / multi_approval，
  auto 不授予采购执行权。〔FR-020、FR-023、Q-039、Q-071、Q-072〕
- 提供 ERP quantity_sug_purchase 仅作对照：核对店铺、SKU、观察截点、库存
  范围、单位与销售窗口后，同量标一致，0 对正数标方向差异，同口径数量不同
  标数量差异，无法对齐标不可比；无自动容差，后三种均保留双方建议并标
  「待计划员复核」，本模块不生成采购草稿、不写 ERP。ERP 对照属受保护读取：
  提供对照数据时须同时提供 ERP 授权映射并校验接口与店仓交集，缺映射或接口
  拒绝即停止（MissingErpMapping/PermissionDenied），不换高权账号重试。
  〔FR-019、FR-036、Q-037、Q-038〕
- 计算纯确定性、无共享可变状态、不调用模型、不产生草稿/PO/ERP 写入；
  同输入重复或并发计算一致。〔FR-019、C-07、ACC-203、ACC-231〕

边界说明（T-310 契约）：``Shipment.qty`` 语义为同一 SKU、同一补货范围内
尚未计入现货的剩余数量（FR-021）。本模块仅原样转发匹配的货件明细，不做
二次抵扣；货件所报数量是否确为「已剔除已入库部分」的剩余量，无法从汇总
库存快照反查，需由上游数据提供方按 FR-021 保证。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Context, Decimal, InvalidOperation
from enum import StrEnum
from fractions import Fraction

from access.scope import (
    Action,
    ErpRegistry,
    MissingErpMapping,
    PermissionDenied,
    authorize,
    effective_stores,
    require_erp_interface,
)
from supply.route import (
    ApprovalRoute,
    decide_approval_route,
)
from supply.stops import (
    StopCheckInput,
    StopIssue,
    StopReason,
    detect_stops,
    pre_rounding_issues,
)
from supply.transit import Shipment, compute_effective_transit

__all__ = [
    "CANDIDATE_WINDOWS",
    "ERP_SUMMARY_INTERFACE",
    "INVENTORY_SCOPE_V1",
    "NODE_ASIN",
    "NODE_CHILD",
    "NODE_INDEPENDENT",
    "NODE_PARENT",
    "SALES_BASIS_ALREADY_NET",
    "SALES_BASIS_GROSS_MINUS_CANCELLED",
    "ErpComparison",
    "ErpComparisonStatus",
    "ErpReference",
    "InventoryResolution",
    "InventorySnapshot",
    "ReplenishRule",
    "ReplenishmentCalculation",
    "ReplenishmentInputError",
    "ReplenishmentRequest",
    "ReplenishmentResult",
    "ReplenishmentStatus",
    "SalesDay",
    "SalesWindow",
    "SharedInventoryNode",
    "calculate_replenishment",
]

#: 候选自然销售窗口天数，按检查优先级从长到短（FR-019、Q-025）。
CANDIDATE_WINDOWS: tuple[int, ...] = (90, 60, 30, 14, 7, 3)

SALES_BASIS_GROSS_MINUS_CANCELLED = "gross_minus_cancelled"
SALES_BASIS_ALREADY_NET = "already_net"

#: V1.0 库存范围口径：本地已验证可用 + FBA 即时可售 + 有效在途。
INVENTORY_SCOPE_V1 = "local_on_hand+fba_fulfillable+effective_transit"

#: S-002 补货建议汇总接口定位，用于 ERP 受保护读取接口授权校验。
ERP_SUMMARY_INTERFACE = "POST /erp/sc/routing/restocking/analysis/getSummaryList"

NODE_PARENT = "parent"
NODE_CHILD = "child"
NODE_INDEPENDENT = "independent"
NODE_ASIN = "asin"

_SUPPORTED_NODE_TYPES = frozenset({
    NODE_PARENT,
    NODE_CHILD,
    NODE_INDEPENDENT,
    NODE_ASIN,
})


class ReplenishmentInputError(ValueError):
    """请求结构或规则参数非法：不臆造数值，直接拒绝输入。"""


class ReplenishmentStatus(StrEnum):
    """一次补货计算的状态。"""

    OK = "ok"
    """计算通过，可继续生成建议与审批路由。"""

    STOPPED = "stopped"
    """命中停止条件或无法完成计算，不得继续下单。"""


class ErpComparisonStatus(StrEnum):
    """ERP 建议量对照状态（FR-019、Q-037、ACC-230）。"""

    CONSISTENT = "consistent"
    DIRECTION_DIFF = "direction_diff"
    QUANTITY_DIFF = "quantity_diff"
    NOT_COMPARABLE = "not_comparable"

    @property
    def label(self) -> str:
        return _ERP_LABELS[self]


_ERP_LABELS: dict[ErpComparisonStatus, str] = {
    ErpComparisonStatus.CONSISTENT: "一致",
    ErpComparisonStatus.DIRECTION_DIFF: "方向差异",
    ErpComparisonStatus.QUANTITY_DIFF: "数量差异",
    ErpComparisonStatus.NOT_COMPARABLE: "不可比",
}


@dataclass(frozen=True)
class SalesDay:
    """一条日销量明细（FR-019：日期连续、销量非负、取消可核实、促销标记）。"""

    day: object
    qty_sold: object
    qty_cancelled: object
    is_promo: object


@dataclass(frozen=True)
class SalesWindow:
    """一个候选销量窗口（FR-019 输入：window、qty_sold、qty_cancelled、is_promo）。

    - ``net_basis=True`` 表示来源已净扣取消，``qty_sold`` 即净销量，不再二次
      扣减 ``qty_cancelled``。
    - ``complete=False`` 表示窗口不完整，不参与选取。
    - ``days`` 提供日明细时，逐日校验日期连续、促销标记与取消量，并核对汇总。
    - ``is_promo`` / 日 ``is_promo`` 必须明确为 ``False`` 才视为确认无促销；
      ``True`` 整窗排除，省略或 ``None`` 等未知标记不能推定非促销。
    """

    window_days: object
    qty_sold: object = None
    qty_cancelled: object = None
    is_promo: object = None
    complete: object = True
    net_basis: object = False
    days: object = ()


@dataclass(frozen=True)
class SharedInventoryNode:
    """共享库存池中的一行（FR-019：parent、child、independent、asin 节点）。"""

    pool_id: object
    node_type: object
    qty: object = None
    sku: object = None


@dataclass(frozen=True)
class InventorySnapshot:
    """库存快照（FR-019 输入：本地已验证来源、fba、reserved、unavailable 等）。"""

    fba: object = None
    sc_quantity_local_valid: object = None
    product_valid_num: object = None
    balances_available: object = None
    shared_nodes: object = ()
    physical_total: object = None
    reserved: object = None
    unavailable: object = None
    pending_transfer: object = None
    pending_inspection: object = None
    snapshot_at: object = None


@dataclass(frozen=True)
class ReplenishRule:
    """补货规则（FR-019 输入：交期、安全天数、MOQ、箱规、单位成本、预算）。"""

    lead_time_days: object
    safety_days: object
    moq: object
    carton: object
    unit_cost: object = None
    budget: object = None


@dataclass(frozen=True)
class ErpReference:
    """外部 ERP 补货建议对照数据（不接真实 ERP，无网络调用）。"""

    store: object
    sku: object
    observation_date: object
    inventory_scope: object
    unit: object
    quantity_sug_purchase: object
    window_days: object = None


@dataclass(frozen=True)
class ReplenishmentRequest:
    """一次补货计算请求。"""

    identity: object
    sku: object
    scope: object
    as_of: object
    idempotency_key: object
    unit: object
    sales_windows: object
    inventory: object
    shipments: object
    rule: object
    candidate_suppliers: object = None
    existing_draft: object = None
    erp_reference: object = None
    erp_registry: object = None
    erp_interface: object = ERP_SUMMARY_INTERFACE


@dataclass(frozen=True)
class InventoryResolution:
    """库存解析结果：实际抵扣的本地现存与 FBA，以及仅列示不抵扣的项。"""

    on_hand: int
    fba: int
    local_sources: tuple[str, ...]
    excluded_reserved: int | None
    excluded_unavailable: int | None
    pending_transfer: int | None
    pending_inspection: int | None


@dataclass(frozen=True)
class ReplenishmentCalculation:
    """补货计算的中间值与最终结果（FR-019 输出）。"""

    sku: str
    scope: str
    as_of: date
    unit: str
    window_days: int
    window_start: date
    window_end: date
    net_sales_qty: int
    sales_basis: str
    daily_avg: Fraction
    lead_time_days: int
    safety_days: int
    target_date: date
    target_stock: Fraction
    on_hand: int
    fba: int
    effective_transit: int
    net_gap: Fraction
    moq: int
    carton: int
    suggested_qty: int
    unit_cost: Decimal | None
    cargo_value_cny: Decimal | None


@dataclass(frozen=True)
class ErpComparison:
    """Agent 建议补货量与 ERP quantity_sug_purchase 的对照结果。"""

    status: ErpComparisonStatus
    label: str
    agent_qty: int
    erp_qty: int | None
    review_required: bool
    message: str
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReplenishmentResult:
    """一次补货计算的结果：通过时含审批路由与 ERP 对照，停止时含原因与提示。"""

    status: ReplenishmentStatus
    calculation: ReplenishmentCalculation | None = None
    inventory: InventoryResolution | None = None
    stop_reason: StopReason | None = None
    other_reasons: tuple[StopReason, ...] = ()
    message: str | None = None
    approval_route: ApprovalRoute | None = None
    approval_policy_version: str | None = None
    erp_comparison: ErpComparison | None = None
    review_required: bool = False
    purchase_execution_granted: bool = False
    draft_created: bool = False
    erp_writes: int = 0
    model_calls: int = 0

    @property
    def stopped(self) -> bool:
        return self.status is ReplenishmentStatus.STOPPED


# ---------------------------------------------------------------------------
# 通用取值与校验辅助
# ---------------------------------------------------------------------------


_MISSING = object()


def _get_field(obj: object, name: str, default: object = None) -> object:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _raw_field(
    obj: object,
    name: str,
    aliases: tuple[str, ...] = (),
) -> tuple[bool, object]:
    """从 dataclass 或映射读取字段，返回 (是否存在, 值)。"""
    if isinstance(obj, Mapping):
        for key in (name, *aliases):
            if key in obj:
                return True, obj[key]
        return False, None
    if hasattr(obj, name):
        return True, getattr(obj, name)
    for alias in aliases:
        if hasattr(obj, alias):
            return True, getattr(obj, alias)
    return False, None


def _is_non_negative_int(value: object) -> bool:
    return type(value) is int and value >= 0


def _is_blank_text(value: object) -> bool:
    return not isinstance(value, str) or not value.strip()


def _is_date_only(value: object) -> bool:
    return isinstance(value, date) and not isinstance(value, datetime)


# ---------------------------------------------------------------------------
# 销量窗口清洗与选择
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _SelectedWindow:
    window_days: int
    start_date: date
    end_date: date
    net_sales_qty: int
    basis: str
    net_basis: bool


def _candidate_windows(raw: object) -> list[object]:
    if raw is None or isinstance(raw, (str, bytes, bytearray)):
        return []
    if isinstance(raw, SalesWindow):
        return [raw]
    if isinstance(raw, Mapping):
        return [raw]
    if isinstance(raw, Sequence):
        return list(raw)
    return []


def _parse_daily_rows(
    raw_days: object,
    *,
    window_days: int,
    as_of: date,
    net_basis: bool,
) -> tuple[list[tuple[date, int, int]] | None, str | None]:
    if isinstance(raw_days, (str, bytes, bytearray)) or not isinstance(raw_days, Sequence):
        return None, "窗口日明细格式无效"
    if len(raw_days) != window_days:
        return None, f"{window_days} 天窗口日明细缺少日期"
    end_expected = as_of - timedelta(days=1)
    start_expected = end_expected - timedelta(days=window_days - 1)
    expected_days = {
        date.fromordinal(start_expected.toordinal() + offset)
        for offset in range(window_days)
    }
    parsed: list[tuple[date, int, int]] = []
    seen_days: set[date] = set()
    for row in raw_days:
        if not isinstance(row, (SalesDay, Mapping)):
            return None, f"{window_days} 天窗口日明细格式无效"
        day = _get_field(row, "day", _MISSING)
        if day is _MISSING:
            day = _get_field(row, "date", _MISSING)
        if not _is_date_only(day):
            return None, f"{window_days} 天窗口日期无效"
        if day in seen_days:
            return None, f"{window_days} 天窗口日期重复"
        seen_days.add(day)
        sold = _get_field(row, "qty_sold")
        if not _is_non_negative_int(sold):
            if sold is None:
                return None, f"{window_days} 天窗口存在销量未知日"
            if type(sold) is int and sold < 0:
                return None, f"{window_days} 天窗口存在负销量"
            return None, f"{window_days} 天窗口销量数据无效"
        cancelled = _get_field(row, "qty_cancelled")
        if net_basis:
            cancelled_value = 0
        else:
            if cancelled is None:
                return None, f"{window_days} 天窗口取消量未知"
            if not _is_non_negative_int(cancelled):
                if type(cancelled) is int and cancelled < 0:
                    return None, f"{window_days} 天窗口取消量为负"
                return None, f"{window_days} 天窗口取消量无效"
            if cancelled > sold:
                return None, f"{window_days} 天窗口取消量超过销量"
            cancelled_value = cancelled
        promo = _get_field(row, "is_promo", _MISSING)
        if promo is True:
            return None, f"{window_days} 天窗口含促销日"
        if promo is not False:
            return None, f"{window_days} 天窗口促销标识未知"
        parsed.append((day, sold, cancelled_value))
    if seen_days != expected_days:
        return None, f"{window_days} 天窗口缺少日期"
    return parsed, None


def _clean_sales_window(
    raw: object,
    as_of: date,
) -> tuple[_SelectedWindow | None, str | None]:
    if raw is None or isinstance(raw, (int, float, bool, str, bytes, bytearray)):
        return None, "窗口格式无效"
    has_wd, wd_raw = _raw_field(raw, "window_days", ("window",))
    if not has_wd or type(wd_raw) is not int or wd_raw not in CANDIDATE_WINDOWS:
        return None, "窗口天数无效或不受支持"
    window_days = wd_raw

    has_complete, complete = _raw_field(raw, "complete")
    if has_complete and complete is not True:
        return None, f"{window_days} 天窗口不完整"

    has_net_basis, net_basis_raw = _raw_field(raw, "net_basis", ("already_net",))
    if has_net_basis and not isinstance(net_basis_raw, bool):
        return None, f"{window_days} 天窗口净额口径标识无效"
    net_basis = bool(net_basis_raw) if has_net_basis else False

    has_q_sold, q_sold_raw = _raw_field(raw, "qty_sold")
    has_net_sales, net_sales_raw = _raw_field(raw, "net_sales_qty")
    if (
        has_net_sales
        and net_sales_raw is not None
        and (not has_q_sold or q_sold_raw is None)
    ):
        q_sold_raw = net_sales_raw
        has_q_sold = True
        net_basis = True
    has_q_cancelled, q_cancelled_raw = _raw_field(raw, "qty_cancelled")

    has_days, days_raw = _raw_field(raw, "days")
    daily_rows: list[object] = []
    if has_days and days_raw not in (None, (), []):
        if isinstance(days_raw, (str, bytes, bytearray)) or not isinstance(
            days_raw, Sequence
        ):
            return None, f"{window_days} 天窗口日明细格式无效"
        daily_rows = list(days_raw)

    end_date = as_of - timedelta(days=1)
    start_date = end_date - timedelta(days=window_days - 1)

    if daily_rows:
        has_promo, promo_raw = _raw_field(raw, "is_promo")
        if has_promo and promo_raw is True:
            return None, f"{window_days} 天窗口含促销"
        parsed, error = _parse_daily_rows(
            daily_rows,
            window_days=window_days,
            as_of=as_of,
            net_basis=net_basis,
        )
        if error is not None or parsed is None:
            return None, error
        total_sold = sum(row[1] for row in parsed)
        total_cancelled = sum(row[2] for row in parsed)
        if has_q_sold and q_sold_raw is not None:
            if not _is_non_negative_int(q_sold_raw) or q_sold_raw != total_sold:
                return None, f"{window_days} 天窗口日明细与汇总销量不一致"
        if (
            not net_basis
            and has_q_cancelled
            and q_cancelled_raw is not None
            and (
                not _is_non_negative_int(q_cancelled_raw)
                or q_cancelled_raw != total_cancelled
            )
        ):
            return None, f"{window_days} 天窗口日明细与汇总取消量不一致"
        net_qty = total_sold if net_basis else total_sold - total_cancelled
        basis = SALES_BASIS_ALREADY_NET if net_basis else SALES_BASIS_GROSS_MINUS_CANCELLED
        return (
            _SelectedWindow(
                window_days=window_days,
                start_date=start_date,
                end_date=end_date,
                net_sales_qty=net_qty,
                basis=basis,
                net_basis=net_basis,
            ),
            None,
        )

    # 无日明细：使用汇总字段，必须明确确认无促销且取消可核实。
    has_promo, promo_raw = _raw_field(raw, "is_promo")
    if not has_promo:
        return None, f"{window_days} 天窗口促销标识未知"
    if promo_raw is True:
        return None, f"{window_days} 天窗口含促销"
    if promo_raw is not False:
        return None, f"{window_days} 天窗口促销标识未知"
    if not has_q_sold or not _is_non_negative_int(q_sold_raw):
        if q_sold_raw is None:
            return None, f"{window_days} 天窗口销量缺失"
        if type(q_sold_raw) is int and q_sold_raw < 0:
            return None, f"{window_days} 天窗口存在负销量"
        return None, f"{window_days} 天窗口销量数据无效"
    sold = q_sold_raw
    if net_basis:
        net_qty = sold
        basis = SALES_BASIS_ALREADY_NET
    else:
        if not has_q_cancelled or q_cancelled_raw is None:
            return None, f"{window_days} 天窗口取消量未知"
        if not _is_non_negative_int(q_cancelled_raw):
            if type(q_cancelled_raw) is int and q_cancelled_raw < 0:
                return None, f"{window_days} 天窗口取消量为负"
            return None, f"{window_days} 天窗口取消量无效"
        if q_cancelled_raw > sold:
            return None, f"{window_days} 天窗口取消量超过销量"
        net_qty = sold - q_cancelled_raw
        basis = SALES_BASIS_GROSS_MINUS_CANCELLED
    return (
        _SelectedWindow(
            window_days=window_days,
            start_date=start_date,
            end_date=end_date,
            net_sales_qty=net_qty,
            basis=basis,
            net_basis=net_basis,
        ),
        None,
    )


def _select_sales_window(
    raw_windows: object,
    as_of: date,
) -> tuple[_SelectedWindow | None, tuple[str, ...]]:
    cleaned: dict[int, _SelectedWindow] = {}
    conflicted: set[int] = set()
    reasons: list[str] = []
    for raw in _candidate_windows(raw_windows):
        selected, error = _clean_sales_window(raw, as_of)
        if selected is None:
            if error is not None:
                reasons.append(error)
            continue
        existing = cleaned.get(selected.window_days)
        if existing is None:
            cleaned[selected.window_days] = selected
        elif existing != selected:
            conflicted.add(selected.window_days)
    for window_days in conflicted:
        cleaned.pop(window_days, None)
        reasons.append(f"{window_days} 天窗口定义冲突")
    for window_days in CANDIDATE_WINDOWS:
        if window_days in cleaned:
            return cleaned[window_days], tuple(reasons)
    return None, tuple(reasons)


# ---------------------------------------------------------------------------
# 库存来源解析
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _InventoryOutcome:
    resolution: InventoryResolution | None
    error: str | None = None


def _resolve_shared_nodes(
    nodes: Sequence[object],
    sku: str,
) -> tuple[int | None, str | None]:
    pools: dict[str, list[dict[str, object]]] = {}
    for node in nodes:
        if not isinstance(node, (SharedInventoryNode, Mapping)):
            return None, "共享库存节点格式无效，停止补货（negative_inventory）"
        pool_id = _get_field(node, "pool_id")
        node_type = _get_field(node, "node_type")
        qty = _get_field(node, "qty")
        node_sku = _get_field(node, "sku")
        if _is_blank_text(pool_id):
            return None, "共享库存节点缺少池标识，停止补货（negative_inventory）"
        if node_type not in _SUPPORTED_NODE_TYPES:
            return None, "共享库存节点类型无效，停止补货（negative_inventory）"
        if not _is_non_negative_int(qty):
            return None, "共享库存节点数量无效（须为非负整数），停止补货（negative_inventory）"
        if node_type in {NODE_CHILD, NODE_INDEPENDENT} and _is_blank_text(node_sku):
            return None, "共享库存节点缺少 SKU，无法分配，停止补货（negative_inventory）"
        pools.setdefault(pool_id, []).append({
            "node_type": node_type,
            "qty": qty,
            "sku": node_sku,
        })

    total = 0
    for _pool_id, rows in pools.items():
        containers = [
            row for row in rows if row["node_type"] in {NODE_PARENT, NODE_ASIN}
        ]
        children = [row for row in rows if row["node_type"] == NODE_CHILD]
        independent = [row for row in rows if row["node_type"] == NODE_INDEPENDENT]
        if independent and (containers or children):
            return None, (
                "共享库存池节点关系不明（独立节点与父子/ASIN 节点混用），"
                "停止补货（negative_inventory）"
            )
        if independent:
            total += sum(
                row["qty"] for row in independent if row["sku"] == sku
            )
            continue
        if len(containers) > 1:
            return None, "共享库存池存在多个汇总节点，关系不明，停止补货（negative_inventory）"
        if not children:
            if containers:
                return None, (
                    "共享库存池未分配（缺少按 SKU 的分配依据），"
                    "停止单 SKU 自动补货（negative_inventory）"
                )
            continue
        child_total = sum(row["qty"] for row in children)
        if containers and containers[0]["qty"] is not None:
            container_qty = containers[0]["qty"]
            if child_total > container_qty:
                return None, (
                    f"共享库存池分配数量冲突：子行合计 {child_total} 超过汇总 "
                    f"{container_qty}，停止补货（negative_inventory）"
                )
            if child_total < container_qty:
                return None, (
                    f"共享库存池存在未分配余量：子行合计 {child_total} 小于汇总 "
                    f"{container_qty}，缺分配依据，停止补货（negative_inventory）"
                )
        total += sum(row["qty"] for row in children if row["sku"] == sku)
    return total, None


def _resolve_inventory(raw: object, sku: str) -> _InventoryOutcome:
    if not isinstance(raw, (InventorySnapshot, Mapping)):
        return _InventoryOutcome(
            None,
            "库存快照资料缺失或格式无效，停止补货（negative_inventory）",
        )

    problems: list[str] = []
    reserved = _get_field(raw, "reserved")
    unavailable = _get_field(raw, "unavailable")
    pending_transfer = _get_field(raw, "pending_transfer")
    pending_inspection = _get_field(raw, "pending_inspection")
    snapshot_at = _get_field(raw, "snapshot_at")
    metadata = (
        ("reserved", reserved),
        ("unavailable", unavailable),
        ("pending_transfer", pending_transfer),
        ("pending_inspection", pending_inspection),
    )
    for name, value in metadata:
        if value is not None and not _is_non_negative_int(value):
            problems.append(f"库存 {name} 资料无效（须为非负整数）")
    if snapshot_at is not None and not _is_date_only(snapshot_at):
        problems.append("库存快照时间 snapshot_at 格式无效")

    source_fields = (
        ("sc_quantity_local_valid", _get_field(raw, "sc_quantity_local_valid")),
        ("product_valid_num", _get_field(raw, "product_valid_num")),
        ("balances_available", _get_field(raw, "balances_available")),
    )
    provided_sources = [
        (name, value) for name, value in source_fields if value is not None
    ]
    local_source_names: list[str] = []
    local_from_fields: int | None = None
    invalid_source = False
    for name, value in provided_sources:
        if not _is_non_negative_int(value):
            problems.append(f"本地库存来源 {name} 无效（须为非负整数）")
            invalid_source = True
    if not invalid_source and provided_sources:
        values = [value for _name, value in provided_sources]
        if len(set(values)) > 1:
            detail = "，".join(
                f"{name}={value}" for name, value in provided_sources
            )
            problems.append(f"本地库存来源冲突无法解释（{detail}）")
        else:
            local_from_fields = values[0]
            local_source_names = [name for name, _value in provided_sources]

    shared_value: int | None = None
    shared_raw = _get_field(raw, "shared_nodes", ())
    if shared_raw not in (None, (), []):
        if isinstance(shared_raw, (str, bytes, bytearray)) or not isinstance(
            shared_raw, Sequence
        ):
            problems.append("共享库存节点资料格式无效")
        else:
            shared_value, shared_error = _resolve_shared_nodes(
                list(shared_raw), sku
            )
            if shared_error is not None:
                problems.append(shared_error.removesuffix("，停止补货（negative_inventory）"))
        if shared_value is not None and local_from_fields is not None:
            if shared_value != local_from_fields:
                problems.append(
                    "本地库存来源冲突无法解释"
                    f"（已验证来源 {local_from_fields} 与共享池核算 {shared_value} 不一致）"
                )
            else:
                local_source_names.append("shared_pool")
        elif shared_value is not None:
            local_from_fields = shared_value
            local_source_names.append("shared_pool")

    if (
        not provided_sources
        and shared_value is None
        and not invalid_source
        and not problems
    ):
        physical_total = _get_field(raw, "physical_total")
        if physical_total is not None:
            problems.append("仅提供物理总量且扣减关系不明，不能直接转为可用库存")
        else:
            problems.append("库存资料缺失（缺少已验证的本地可用量来源）")

    fba = _get_field(raw, "fba")
    if fba is None:
        problems.append("库存 FBA 资料缺失（fba）")
    elif not _is_non_negative_int(fba):
        if type(fba) is int and fba < 0:
            problems.append(f"库存 FBA 为负（{fba}）")
        else:
            problems.append("库存 FBA 数量无效（须为非负整数）")

    if problems:
        detail = "；".join(
            item.removesuffix("，停止补货（negative_inventory）")
            for item in problems
        )
        return _InventoryOutcome(
            None,
            f"{detail}，停止补货（negative_inventory）",
        )
    assert local_from_fields is not None and fba is not None
    resolution = InventoryResolution(
        on_hand=local_from_fields,
        fba=fba,
        local_sources=tuple(local_source_names),
        excluded_reserved=reserved if reserved is not None else None,
        excluded_unavailable=unavailable if unavailable is not None else None,
        pending_transfer=pending_transfer if pending_transfer is not None else None,
        pending_inspection=(
            pending_inspection if pending_inspection is not None else None
        ),
    )
    return _InventoryOutcome(resolution)


# ---------------------------------------------------------------------------
# 停止结果组装
# ---------------------------------------------------------------------------


def _stop_message(issues: Sequence[StopIssue]) -> str:
    primary = issues[0]
    message = primary.message
    others = issues[1:]
    if others:
        message = f"{message}；同时命中：" + "；".join(i.message for i in others)
    return message


def _stopped_result(
    issues: Sequence[StopIssue],
    *,
    calculation: ReplenishmentCalculation | None = None,
    inventory: InventoryResolution | None = None,
) -> ReplenishmentResult:
    primary = issues[0]
    return ReplenishmentResult(
        status=ReplenishmentStatus.STOPPED,
        calculation=calculation,
        inventory=inventory,
        stop_reason=primary.reason,
        other_reasons=tuple(issue.reason for issue in issues[1:]),
        message=_stop_message(issues),
        approval_route=None,
        approval_policy_version=None,
        erp_comparison=None,
        review_required=False,
        purchase_execution_granted=False,
        draft_created=False,
        erp_writes=0,
        model_calls=0,
    )


# ---------------------------------------------------------------------------
# 金额与 ERP 对照
# ---------------------------------------------------------------------------


def _parse_unit_cost(raw: object) -> tuple[Decimal | None, object]:
    """解析单位成本。返回 (有效非负 Decimal 或 None, 交给 T-303 的货值原值)。"""
    if raw is None:
        return None, None
    if isinstance(raw, bool) or not isinstance(raw, (Decimal, int, str)):
        return None, raw
    try:
        value = Decimal(raw, context=Context(traps=[InvalidOperation]))
    except (InvalidOperation, ValueError, TypeError):
        return None, raw
    if not value.is_finite() or value < 0:
        return None, raw
    return value, value


def _compare_erp(
    reference: object,
    *,
    agent_qty: int,
    selected: _SelectedWindow,
    scope: str,
    sku: str,
    as_of: date,
    unit: str,
) -> ErpComparison:
    reasons: list[str] = []
    store = _get_field(reference, "store")
    if not isinstance(store, str) or not store.strip() or store != scope:
        reasons.append("店铺不一致")
    ref_sku = _get_field(reference, "sku")
    if not isinstance(ref_sku, str) or not ref_sku.strip() or ref_sku != sku:
        reasons.append("SKU不一致")
    ref_date = _get_field(reference, "observation_date")
    if not _is_date_only(ref_date) or ref_date != as_of:
        reasons.append("观察截点不一致")
    ref_inventory_scope = _get_field(reference, "inventory_scope")
    if ref_inventory_scope != INVENTORY_SCOPE_V1:
        reasons.append("库存范围不一致")
    ref_unit = _get_field(reference, "unit")
    if not isinstance(ref_unit, str) or not ref_unit.strip() or ref_unit != unit:
        reasons.append("单位不一致")
    ref_window = _get_field(reference, "window_days")
    if not isinstance(ref_window, int) or isinstance(ref_window, bool):
        reasons.append("销售窗口缺失或无法对齐")
    elif ref_window != selected.window_days:
        reasons.append(
            f"销售窗口不一致（Agent {selected.window_days} 天，ERP {ref_window} 天）"
        )

    raw_qty = _get_field(reference, "quantity_sug_purchase")
    if _is_non_negative_int(raw_qty):
        erp_qty: int | None = raw_qty
    else:
        erp_qty = None
        reasons.append("ERP 建议量无效（须为非负整数）")

    if reasons:
        erp_display = str(erp_qty) if erp_qty is not None else "无效"
        message = (
            "无法对齐：" + "；".join(reasons)
            + f"；保留双方建议量（Agent {agent_qty}，ERP {erp_display}）；"
            "待计划员复核"
        )
        return ErpComparison(
            status=ErpComparisonStatus.NOT_COMPARABLE,
            label=ErpComparisonStatus.NOT_COMPARABLE.label,
            agent_qty=agent_qty,
            erp_qty=erp_qty,
            review_required=True,
            message=message,
            reasons=tuple(reasons),
        )

    assert erp_qty is not None
    if agent_qty == erp_qty:
        return ErpComparison(
            status=ErpComparisonStatus.CONSISTENT,
            label=ErpComparisonStatus.CONSISTENT.label,
            agent_qty=agent_qty,
            erp_qty=erp_qty,
            review_required=False,
            message=f"ERP 建议量与 Agent 一致（{agent_qty} {unit}）",
            reasons=(),
        )
    if (agent_qty == 0) != (erp_qty == 0):
        return ErpComparison(
            status=ErpComparisonStatus.DIRECTION_DIFF,
            label=ErpComparisonStatus.DIRECTION_DIFF.label,
            agent_qty=agent_qty,
            erp_qty=erp_qty,
            review_required=True,
            message=(
                f"方向差异：Agent 建议补货 {agent_qty}，ERP 建议 {erp_qty}；"
                "保留双方建议量；待计划员复核"
            ),
            reasons=(),
        )
    return ErpComparison(
        status=ErpComparisonStatus.QUANTITY_DIFF,
        label=ErpComparisonStatus.QUANTITY_DIFF.label,
        agent_qty=agent_qty,
        erp_qty=erp_qty,
        review_required=True,
        message=(
            f"数量差异：Agent 建议 {agent_qty}，ERP 建议 {erp_qty}，"
            "无自动容差；保留双方建议量；待计划员复核"
        ),
        reasons=(),
    )


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def _validate_base(request: ReplenishmentRequest) -> tuple[str, str, date, str, str]:
    if _is_blank_text(request.sku):
        raise ReplenishmentInputError("sku 必须是非空白文本")
    if _is_blank_text(request.scope):
        raise ReplenishmentInputError("scope 必须是非空白文本（店铺或补货范围标识）")
    if not _is_date_only(request.as_of):
        raise ReplenishmentInputError("观察日 as_of 必须是 date")
    if _is_blank_text(request.unit):
        raise ReplenishmentInputError("计量单位 unit 必须是非空白文本")
    if _is_blank_text(request.idempotency_key):
        raise ReplenishmentInputError("幂等键必须是非空白文本，请补充幂等键")
    return (
        request.sku,
        request.scope,
        request.as_of,
        request.unit,
        request.idempotency_key,
    )


def _validate_rule_structure(rule: object) -> tuple[int, int, int]:
    """校验规则字段的类型与范围。

    FR-019/FR-020 要求「规则资料不足按停止条件处理」，但 Q-071 固定的六类
    stop_reason 只覆盖箱规（invalid_carton）与货值/预算（budget_conflict），
    未规定 lead_time_days、safety_days、moq 的归类；在确认前不臆造停止代码，
    以结构输入错误拒绝并登记待确认口径。
    """
    if not isinstance(rule, ReplenishRule):
        raise ReplenishmentInputError("补货规则必须是 ReplenishRule")
    lead = rule.lead_time_days
    safety = rule.safety_days
    moq = rule.moq
    if not _is_non_negative_int(lead):
        raise ReplenishmentInputError("交期天数 lead_time_days 必须是非负整数")
    if not _is_non_negative_int(safety):
        raise ReplenishmentInputError("安全天数 safety_days 必须是非负整数")
    if not _is_non_negative_int(moq):
        raise ReplenishmentInputError("MOQ 必须是非负整数")
    return lead, safety, moq


def _authorize_erp_read(
    request: ReplenishmentRequest,
    identity: object,
    scope: str,
) -> None:
    if request.erp_reference is None:
        return
    if _is_blank_text(request.erp_interface):
        raise ReplenishmentInputError("ERP 接口标识必须是非空白文本")
    registry = request.erp_registry
    if registry is None:
        raise MissingErpMapping(
            "缺少映射：未提供 ERP 店仓授权映射，ERP 受保护读取停止"
            "（FR-036、Q-038）"
        )
    if not isinstance(registry, ErpRegistry):
        raise ReplenishmentInputError("erp_registry 必须是 ErpRegistry")
    assert identity is not None
    authorization = registry.authorization_for(identity)  # type: ignore[arg-type]
    require_erp_interface(authorization, request.erp_interface)
    allowed = effective_stores(identity, authorization)  # type: ignore[arg-type]
    if scope not in allowed:
        raise PermissionDenied("没有该店仓的 ERP 读取权限，操作停止且不以高权账号重试")


def calculate_replenishment(request: ReplenishmentRequest) -> ReplenishmentResult:
    """按 V1.0 确定性公式计算补货建议并对照 ERP 建议量。

    返回 :class:`ReplenishmentResult`；身份不明、越权读取或 ERP 受保护读取被
    拒绝时抛 :class:`access.scope.PermissionDenied`（不重试、不写任何状态）。
    结构输入非法抛 :class:`ReplenishmentInputError`。业务异常按 FR-020/FR-021
    停止：停止结果不给出审批路由，不生成草稿，不写 ERP，不调用模型。
    """
    if not isinstance(request, ReplenishmentRequest):
        raise ReplenishmentInputError(
            "补货计算请求必须是 ReplenishmentRequest"
        )
    authorize(request.identity, Action.READ)
    sku, scope, as_of, unit, idempotency_key = _validate_base(request)
    assert request.identity is not None
    if not isinstance(scope, str) or scope not in request.identity.stores:
        raise PermissionDenied("没有该店仓的读取权限，操作被拒绝")
    lead_time_days, safety_days, moq = _validate_rule_structure(request.rule)
    rule = request.rule
    assert isinstance(rule, ReplenishRule)

    _authorize_erp_read(request, request.identity, scope)

    selected, _sales_reasons = _select_sales_window(request.sales_windows, as_of)
    inventory_outcome = _resolve_inventory(request.inventory, sku)

    pre_issues: list[StopIssue] = []
    if selected is None:
        pre_issues.append(
            StopIssue(
                StopReason.MISSING_SALES,
                "销量窗口缺失或全部不可核实，无法计算日均销量，"
                "停止补货（missing_sales）",
            )
        )
    if inventory_outcome.resolution is None:
        pre_issues.append(
            StopIssue(
                StopReason.NEGATIVE_INVENTORY,
                inventory_outcome.error
                or "库存资料不足，停止补货（negative_inventory）",
            )
        )
    if pre_issues:
        return _stopped_result(pre_issues, inventory=inventory_outcome.resolution)
    assert selected is not None and inventory_outcome.resolution is not None
    resolution = inventory_outcome.resolution

    rounding_payload = StopCheckInput(
        sales_windows=(selected,),
        on_hand=resolution.on_hand,
        fba=resolution.fba,
        carton=rule.carton,
    )
    rounding_issues = pre_rounding_issues(rounding_payload)
    if rounding_issues:
        return _stopped_result(rounding_issues, inventory=resolution)

    target_date = as_of + timedelta(days=lead_time_days)
    daily_avg = Fraction(selected.net_sales_qty, selected.window_days)
    target_stock = daily_avg * (lead_time_days + safety_days)
    effective_transit = compute_effective_transit(
        request.shipments,
        target_date,
        sku=sku,
        scope=scope,
    )
    net_gap = max(
        Fraction(0),
        target_stock - resolution.on_hand - resolution.fba - effective_transit,
    )
    carton = rule.carton
    assert type(carton) is int and carton > 0
    if net_gap == 0:
        suggested_qty = 0
    else:
        rounding_base = max(net_gap, Fraction(moq))
        suggested_qty = math.ceil(rounding_base / carton) * carton

    unit_cost, cargo_for_stop = _parse_unit_cost(rule.unit_cost)
    cargo_value: Decimal | None = None
    if unit_cost is not None:
        # 乘积最多占两个因数的有效位数之和，预算与审批均使用未舍入值。
        quantity = Decimal(suggested_qty)
        precision = len(unit_cost.as_tuple().digits) + len(quantity.as_tuple().digits)
        cargo_value = Context(prec=precision).multiply(unit_cost, quantity)
        cargo_for_stop = cargo_value

    calculation = ReplenishmentCalculation(
        sku=sku,
        scope=scope,
        as_of=as_of,
        unit=unit,
        window_days=selected.window_days,
        window_start=selected.start_date,
        window_end=selected.end_date,
        net_sales_qty=selected.net_sales_qty,
        sales_basis=selected.basis,
        daily_avg=daily_avg,
        lead_time_days=lead_time_days,
        safety_days=safety_days,
        target_date=target_date,
        target_stock=target_stock,
        on_hand=resolution.on_hand,
        fba=resolution.fba,
        effective_transit=effective_transit,
        net_gap=net_gap,
        moq=moq,
        carton=carton,
        suggested_qty=suggested_qty,
        unit_cost=unit_cost,
        cargo_value_cny=cargo_value,
    )

    stop_payload = StopCheckInput(
        sales_windows=(selected,),
        on_hand=resolution.on_hand,
        fba=resolution.fba,
        carton=carton,
        cargo_value_cny=cargo_for_stop,
        budget_cny=rule.budget,
        suggested_qty=suggested_qty,
        idempotency_key=idempotency_key,
        existing_draft=request.existing_draft,
        sku=sku,
        observation_date=as_of,
        scope=scope,
        candidate_suppliers=request.candidate_suppliers,
    )
    stop_result = detect_stops(stop_payload)
    if stop_result.stopped:
        assert stop_result.stop_reason is not None
        return ReplenishmentResult(
            status=ReplenishmentStatus.STOPPED,
            calculation=calculation,
            inventory=resolution,
            stop_reason=stop_result.stop_reason,
            other_reasons=stop_result.other_reasons,
            message=stop_result.message,
            approval_route=None,
            approval_policy_version=None,
            erp_comparison=None,
            review_required=False,
            purchase_execution_granted=False,
            draft_created=False,
            erp_writes=0,
            model_calls=0,
        )

    route_decision = decide_approval_route(cargo_value)
    if route_decision is None:
        raise ReplenishmentInputError("货值无效，无法标注审批路由")
    erp_comparison: ErpComparison | None = None
    if request.erp_reference is not None:
        erp_comparison = _compare_erp(
            request.erp_reference,
            agent_qty=suggested_qty,
            selected=selected,
            scope=scope,
            sku=sku,
            as_of=as_of,
            unit=unit,
        )
    return ReplenishmentResult(
        status=ReplenishmentStatus.OK,
        calculation=calculation,
        inventory=resolution,
        stop_reason=None,
        other_reasons=(),
        message=erp_comparison.message if erp_comparison is not None else None,
        approval_route=route_decision.route,
        approval_policy_version=route_decision.policy_version,
        erp_comparison=erp_comparison,
        review_required=(
            erp_comparison.review_required if erp_comparison is not None else False
        ),
        purchase_execution_granted=False,
        draft_created=False,
        erp_writes=0,
        model_calls=0,
    )
