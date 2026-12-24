"""检测六类停止条件（T-303，FR-020）。

补货计算前、取整前、计算后与供应商合规过滤阶段检测异常并停止，返回对应
停止原因与可读提示，不继续下单、不擅自减量：

- 计算前：销量窗口缺失（missing_sales）、库存为负或资料缺失/无效
  （negative_inventory）。〔FR-020 rules、§9.2.3 L2666-2667〕
- 取整前：箱规为 0 或缺失/无效（invalid_carton）。〔L2668〕
- 计算后：货值超预算（budget_conflict，不自动减量）、同幂等键换数量或
  采购意图不一致（idempotency_conflict）。〔L2669-2670、Q-025、Q-051〕
- 供应商合规过滤：无 compliance 为 ``ok`` 的候选供应商
  （no_compliant_supplier）。〔L2671、Q-024〕
- 窗口、库存或规则资料不足以确定口径时同样停止并说明缺失项。〔§9.6 L2928〕
- 零缺口不属于停止原因。〔Q-024、Q-025〕
- 同一输入同时命中多类原因时，按 FR-020 列出顺序返回首个命中原因并附其余
  命中列表，不合并、不吞掉其余异常。〔FR-020 异常与边界、ACC-206〕

输入与输出约定：
- ``StopCheckInput`` 汇总检测所需字段。金额使用 Decimal、整数或十进制文本，
  禁止从浮点构造；按 CNY 原值精确比较，预算等于货值时允许继续
  （ACC-229）。〔ADR-0002、Q-023〕
- ``suggested_qty`` 仅作为已计算建议量原样带回；超预算时不缩放、不生成
  减量后的建议数量。〔FR-020、ACC-206〕
- 幂等冲突以 T-302 已有草稿快照做只读比对，不回显幂等键、SKU、补货范围等
  原始业务标识；仅回显安全格式的草稿编号与数量。〔FR-022、ACC-024〕
- 所有检查函数为纯只读计算，不使用共享可变状态，不产生草稿、PO 或 ERP
  写入；停止结果由调用方交 FR-033 账本记录（由后续任务承接）。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Context, Decimal, InvalidOperation
from enum import StrEnum

from access.scope import PermissionDenied
from access.scope.identity import freeze_grants
from supply.dedup import Draft

__all__ = [
    "STOP_REASON_ORDER",
    "StopCheckInput",
    "StopIssue",
    "StopReason",
    "StopResult",
    "StopStatus",
    "SupplierCandidate",
    "detect_stops",
    "find_stop_issues",
    "post_calculation_issues",
    "pre_calculation_issues",
    "pre_rounding_issues",
    "supplier_compliance_issues",
]


class StopReason(StrEnum):
    """六类固定停止原因代码（FR-020、§9.2.3、Q-024）。"""

    MISSING_SALES = "missing_sales"
    """销量窗口缺失。"""

    NEGATIVE_INVENTORY = "negative_inventory"
    """库存为负或库存资料不足以确认非负。"""

    INVALID_CARTON = "invalid_carton"
    """箱规为 0 或缺失/无效。"""

    BUDGET_CONFLICT = "budget_conflict"
    """货值超预算或货值/预算资料不足。"""

    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    """同幂等键换数量或采购意图不一致。"""

    NO_COMPLIANT_SUPPLIER = "no_compliant_supplier"
    """没有 compliance 为 ok 的候选供应商。"""

    @property
    def label(self) -> str:
        """对外可读的停止原因名称，不包含内部实现细节。"""
        return _REASON_LABELS[self]


_REASON_LABELS: dict[StopReason, str] = {
    StopReason.MISSING_SALES: "销量缺失",
    StopReason.NEGATIVE_INVENTORY: "库存为负",
    StopReason.INVALID_CARTON: "箱规非法",
    StopReason.BUDGET_CONFLICT: "货值超预算",
    StopReason.IDEMPOTENCY_CONFLICT: "幂等冲突",
    StopReason.NO_COMPLIANT_SUPPLIER: "无合规供应商",
}

#: 固定检测顺序：计算前 → 取整前 → 计算后 → 供应商合规过滤（FR-020）。
STOP_REASON_ORDER: tuple[StopReason, ...] = (
    StopReason.MISSING_SALES,
    StopReason.NEGATIVE_INVENTORY,
    StopReason.INVALID_CARTON,
    StopReason.BUDGET_CONFLICT,
    StopReason.IDEMPOTENCY_CONFLICT,
    StopReason.NO_COMPLIANT_SUPPLIER,
)


class StopStatus(StrEnum):
    """一次停止条件检测的结果状态。"""

    OK = "ok"
    """未命中停止条件，可继续后续步骤。"""

    STOPPED = "stopped"
    """命中至少一类停止条件，不得继续下单或写入。"""


@dataclass(frozen=True)
class SupplierCandidate:
    """候选供应商及其合规状态（§9.2.2：compliance ≠ "ok" 剔除）。"""

    supplier_id: str
    compliance: object


@dataclass(frozen=True)
class StopCheckInput:
    """停止条件检测输入（FR-020 输入与 FR-019/FR-022 相关字段）。

    - ``sales_windows``：已核实可用的销量窗口数据；``None`` 或空容器/空白文本
      表示销量窗口缺失。窗口清洗本身由 FR-019 承接。
    - ``on_hand`` / ``fba``：库存快照的本地现存与 FBA 可用量；两者均为必填
      非负整数，缺失、为负或无效归 negative_inventory（Q-025 资料不足即停）。
    - ``carton``：箱规取整步长，必须为正整数。
    - ``cargo_value_cny`` / ``budget_cny``：CNY 原值货值与预算。
    - ``suggested_qty``：已计算的建议补货量，原样带回结果，用于核对不减量。
    - ``idempotency_key``、``sku``、``observation_date``、``scope`` 与
      ``existing_draft``：同键幂等比对所需字段；``existing_draft`` 为 T-302
      只读草稿快照。不同键属于 duplicate_intent（Q-050），不在此停止；
      同键时当前请求或已有草稿的 SKU、观察日、补货范围缺失不得静默放行，
      归 idempotency_conflict。
    - ``candidate_suppliers``：候选供应商序列，任一标识有效且 ``compliance == "ok"``
      即通过合规过滤。
    """

    sales_windows: object = None
    on_hand: object = None
    fba: object = None
    carton: object = None
    cargo_value_cny: object = None
    budget_cny: object = None
    suggested_qty: int | None = None
    idempotency_key: object = None
    existing_draft: Draft | None = None
    sku: object = None
    observation_date: object = None
    scope: object = None
    candidate_suppliers: object = None


@dataclass(frozen=True)
class StopIssue:
    """单类停止命中：原因代码与可读说明。"""

    reason: StopReason
    message: str


@dataclass(frozen=True)
class StopResult:
    """停止条件检测结果：状态、首个原因、其余命中与可读提示。

    - ``stop_reason`` 为首个命中原因代码；未命中时为 ``None``。
    - ``other_reasons`` 按固定顺序列出其余命中原因（不重复首项）。
    - ``message`` 为可读停止说明；多类命中时追加其余命中代码与名称。
    - ``suggested_qty`` 原样带回输入建议量，超预算时不减量。
    """

    status: StopStatus
    stop_reason: StopReason | None = None
    message: str | None = None
    other_reasons: tuple[StopReason, ...] = ()
    issues: tuple[StopIssue, ...] = ()
    suggested_qty: int | None = None

    @property
    def stopped(self) -> bool:
        """命中任意停止条件时为真。"""
        return self.status is StopStatus.STOPPED


def _is_missing(value: object) -> bool:
    """判断资料是否缺失：None、空容器或空白文本；数字 0 不是缺失。"""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (bytes, bytearray)):
        return len(value) == 0 or not bytes(value).strip()
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        return len(value) == 0
    return False


def _format_cny(value: Decimal) -> str:
    """以普通十进制文本展示 CNY 原值，不使用科学计数法。"""
    return format(value, "f")


def _parse_cny(label: str, raw: object) -> tuple[Decimal | None, str | None]:
    """解析 CNY 原值；缺失、非法、非有限或负值返回可读问题说明。"""
    if raw is None:
        return None, f"{label}缺失"
    if isinstance(raw, bool) or not isinstance(raw, (Decimal, int, str)):
        return None, f"{label}无效（须为 CNY 十进制金额，禁止浮点）"
    try:
        value = Decimal(raw, context=Context(traps=[InvalidOperation]))
    except (InvalidOperation, ValueError, TypeError):
        return None, f"{label}无效（无法解析为十进制金额）"
    if not value.is_finite():
        return None, f"{label}无效（不是有限数值）"
    if value < 0:
        return None, f"{label}为负（{_format_cny(value)}）"
    return value, None


def _check_sales(payload: StopCheckInput) -> StopIssue | None:
    """计算前：销量窗口缺失检测（missing_sales）。"""
    if _is_missing(payload.sales_windows):
        return StopIssue(
            StopReason.MISSING_SALES,
            "销量窗口缺失，无法计算日均销量，停止补货（missing_sales）",
        )
    return None


def _check_inventory(payload: StopCheckInput) -> StopIssue | None:
    """计算前：库存为负或库存资料不足（negative_inventory）。"""
    problems: list[str] = []
    on_hand = payload.on_hand
    if on_hand is None:
        problems.append("库存资料缺失（on_hand）")
    elif isinstance(on_hand, bool) or not isinstance(on_hand, int):
        problems.append("库存 on_hand 无效（须为非负整数）")
    elif on_hand < 0:
        problems.append(f"库存 on_hand 为负（{on_hand}）")

    fba = payload.fba
    if fba is None:
        problems.append("库存 FBA 资料缺失（fba）")
    elif isinstance(fba, bool) or not isinstance(fba, int):
        problems.append("库存 FBA 数量无效（须为非负整数）")
    elif fba < 0:
        problems.append(f"库存 FBA 为负（{fba}）")

    if not problems:
        return None
    return StopIssue(
        StopReason.NEGATIVE_INVENTORY,
        f"{'，'.join(problems)}，停止补货（negative_inventory）",
    )


def _check_carton(payload: StopCheckInput) -> StopIssue | None:
    """取整前：箱规为 0 或缺失/无效（invalid_carton）。"""
    carton = payload.carton
    if carton is None:
        detail = "箱规缺失"
    elif isinstance(carton, bool) or not isinstance(carton, int):
        detail = "箱规无效（须为正整数）"
    elif carton == 0:
        detail = "箱规为 0"
    elif carton < 0:
        detail = f"箱规为负（{carton}）"
    else:
        return None
    return StopIssue(
        StopReason.INVALID_CARTON,
        f"{detail}，无法取整建议补货量，停止补货（invalid_carton）",
    )


def _check_budget(payload: StopCheckInput) -> StopIssue | None:
    """计算后：货值超预算或货值/预算资料不足（budget_conflict，不减量）。"""
    cargo, cargo_error = _parse_cny("货值", payload.cargo_value_cny)
    budget, budget_error = _parse_cny("预算", payload.budget_cny)
    if cargo_error is not None or budget_error is not None:
        problems = [item for item in (cargo_error, budget_error) if item is not None]
        return StopIssue(
            StopReason.BUDGET_CONFLICT,
            f"{'，'.join(problems)}，无法校验货值是否超预算，停止补货（budget_conflict）",
        )
    assert cargo is not None and budget is not None
    if cargo > budget:
        return StopIssue(
            StopReason.BUDGET_CONFLICT,
            f"货值 {_format_cny(cargo)} CNY 超过预算 {_format_cny(budget)} CNY，"
            "停止补货且不自动减量（budget_conflict）",
        )
    return None


def _safe_draft_label(draft_id: object) -> str:
    """只在诊断中回显安全格式的草稿编号，其余隐藏以避免泄露业务标识。"""
    if isinstance(draft_id, str) and re.fullmatch(r"[A-Za-z]{0,8}-?[0-9]{1,16}", draft_id):
        return draft_id
    return "（已隐藏）"


def _is_missing_scope(value: object) -> bool:
    """补货范围缺失：None/空值，或店仓组合任一部分为空。"""
    if _is_missing(value):
        return True
    if isinstance(value, tuple) and len(value) == 2:
        return any(_is_missing(part) for part in value)
    return False


def _valid_scope(value: object) -> bool:
    try:
        freeze_grants((value,), allow_pairs=True)
    except PermissionDenied:
        return False
    return True


def _check_idempotency(payload: StopCheckInput) -> StopIssue | None:
    """计算后：同幂等键换数量或采购意图不一致/缺失（idempotency_conflict）。"""
    draft = payload.existing_draft
    if draft is None:
        return None
    if not isinstance(draft, Draft):
        return StopIssue(
            StopReason.IDEMPOTENCY_CONFLICT,
            "已有草稿资料无效，无法确认幂等状态，停止补货（idempotency_conflict）",
        )
    # 不同幂等键属于异键重复意图（Q-050），不归入本停止原因。
    if payload.idempotency_key is None or payload.idempotency_key != draft.idempotency_key:
        return None

    label = _safe_draft_label(draft.draft_id)
    quantity = payload.suggested_qty
    draft_valid = type(draft.quantity) is int and draft.quantity > 0
    quantity_valid = type(quantity) is int and quantity > 0
    quantity_mismatch = not draft_valid or not quantity_valid or quantity != draft.quantity

    # Q-025、Q-051：意图字段缺失无法确认一致，不得静默放行。
    intent_problems: list[str] = []
    if _is_missing(payload.sku) or _is_missing(draft.sku):
        intent_problems.append("SKU缺失")
    elif not isinstance(payload.sku, str) or not isinstance(draft.sku, str):
        intent_problems.append("SKU格式无效")
    elif payload.sku != draft.sku:
        intent_problems.append("SKU不一致")

    dates = (payload.observation_date, draft.observation_date)
    if any(_is_missing(day) for day in dates):
        intent_problems.append("观察日缺失")
    elif any(not isinstance(day, date) or isinstance(day, datetime) for day in dates):
        intent_problems.append("观察日格式无效")
    elif payload.observation_date != draft.observation_date:
        intent_problems.append("观察日不一致")

    if _is_missing_scope(payload.scope) or _is_missing_scope(draft.scope):
        intent_problems.append("补货范围缺失")
    elif not (_valid_scope(payload.scope) and _valid_scope(draft.scope)):
        intent_problems.append("补货范围格式无效")
    elif payload.scope != draft.scope:
        intent_problems.append("补货范围不一致")

    if not quantity_mismatch and not intent_problems:
        return None

    if quantity_mismatch:
        if not draft_valid:
            detail = f"同一幂等键已存在草稿 {label}，草稿数量缺失或无效"
        elif quantity_valid:
            detail = (
                f"同一幂等键已存在草稿 {label}（数量 {draft.quantity}），"
                f"本次数量 {quantity} 不一致"
            )
        else:
            detail = (
                f"同一幂等键已存在草稿 {label}（数量 {draft.quantity}），"
                "本次数量缺失或无效"
            )
        if intent_problems:
            detail += f"；且{'、'.join(intent_problems)}"
        message = f"{detail}，停止补货（idempotency_conflict）"
    else:
        message = (
            f"同一幂等键已存在草稿 {label}，但{'、'.join(intent_problems)}，"
            "无法确认采购意图，停止补货（idempotency_conflict）"
        )
    return StopIssue(StopReason.IDEMPOTENCY_CONFLICT, message)


def _check_suppliers(payload: StopCheckInput) -> StopIssue | None:
    """供应商合规过滤：无 compliance 为 ok 的候选供应商（no_compliant_supplier）。"""
    candidates = payload.candidate_suppliers
    if candidates is None:
        return StopIssue(
            StopReason.NO_COMPLIANT_SUPPLIER,
            "候选供应商资料缺失，无合规供应商，停止补货（no_compliant_supplier）",
        )
    if isinstance(candidates, (str, bytes, bytearray)) or not isinstance(
        candidates, Sequence
    ):
        return StopIssue(
            StopReason.NO_COMPLIANT_SUPPLIER,
            "候选供应商资料格式无效，无合规供应商，停止补货（no_compliant_supplier）",
        )
    total = len(candidates)
    if total == 0:
        return StopIssue(
            StopReason.NO_COMPLIANT_SUPPLIER,
            "候选供应商资料为空，无合规供应商，停止补货（no_compliant_supplier）",
        )
    invalid = False
    for item in candidates:
        compliance = item.compliance if isinstance(item, SupplierCandidate) else getattr(
            item, "compliance", None
        )
        supplier_id = getattr(item, "supplier_id", None)
        if not isinstance(supplier_id, str) or not supplier_id.strip() or not isinstance(compliance, str):
            invalid = True
            continue
        if compliance == "ok":
            return None
    if invalid:
        return StopIssue(
            StopReason.NO_COMPLIANT_SUPPLIER,
            "候选供应商资料格式无效，且无合规供应商，停止补货（no_compliant_supplier）",
        )
    return StopIssue(
        StopReason.NO_COMPLIANT_SUPPLIER,
        f"候选供应商 {total} 家，合规状态（compliance）均不为 ok，"
        "无合规供应商，停止补货（no_compliant_supplier）",
    )


def pre_calculation_issues(payload: StopCheckInput) -> tuple[StopIssue, ...]:
    """计算前检测：销量缺失、库存为负/资料不足。"""
    issues: list[StopIssue] = []
    for check in (_check_sales, _check_inventory):
        issue = check(payload)
        if issue is not None:
            issues.append(issue)
    return tuple(issues)


def pre_rounding_issues(payload: StopCheckInput) -> tuple[StopIssue, ...]:
    """取整前检测：箱规为 0 或缺失/无效。"""
    issue = _check_carton(payload)
    return (issue,) if issue is not None else ()


def post_calculation_issues(payload: StopCheckInput) -> tuple[StopIssue, ...]:
    """计算后检测：货值超预算、同幂等键冲突。"""
    issues: list[StopIssue] = []
    for check in (_check_budget, _check_idempotency):
        issue = check(payload)
        if issue is not None:
            issues.append(issue)
    return tuple(issues)


def supplier_compliance_issues(payload: StopCheckInput) -> tuple[StopIssue, ...]:
    """供应商合规过滤：无合规供应商。"""
    issue = _check_suppliers(payload)
    return (issue,) if issue is not None else ()


def find_stop_issues(payload: StopCheckInput) -> tuple[StopIssue, ...]:
    """按固定顺序返回输入命中的全部停止项（只读，无副作用）。"""
    return (
        *pre_calculation_issues(payload),
        *pre_rounding_issues(payload),
        *post_calculation_issues(payload),
        *supplier_compliance_issues(payload),
    )


def detect_stops(payload: StopCheckInput) -> StopResult:
    """检测六类停止条件并返回停止结果。

    同一输入命中多类时，``stop_reason`` 取固定顺序的首个命中原因，
    ``other_reasons`` 附其余命中；``message`` 给出可读说明并列出同时命中项。
    未命中时返回 ``StopStatus.OK``。建议补货量原样带回，超预算不自动减量。
    全程纯只读，不产生草稿、PO 或 ERP 写入。
    """
    issues = find_stop_issues(payload)
    if not issues:
        return StopResult(
            status=StopStatus.OK,
            stop_reason=None,
            message=None,
            other_reasons=(),
            issues=(),
            suggested_qty=payload.suggested_qty,
        )

    primary = issues[0]
    others = issues[1:]
    message = primary.message
    if others:
        extra = "；".join(issue.message for issue in others)
        message = f"{message}；同时命中：{extra}"
    return StopResult(
        status=StopStatus.STOPPED,
        stop_reason=primary.reason,
        message=message,
        other_reasons=tuple(issue.reason for issue in others),
        issues=issues,
        suggested_qty=payload.suggested_qty,
    )
