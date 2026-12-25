"""数量退货率与样本可信度判定（FR-076 / T-503）。

只读纯函数：不修改输入，不产生外部写入，可并发重入。
"""

from __future__ import annotations

from decimal import (
    Decimal,
    Inexact,
    MAX_EMAX,
    MIN_EMIN,
    ROUND_DOWN,
    Rounded,
    localcontext,
)

from finance.precision import display_percent, ratio_percent

from .models import (
    CONFIDENCE_NORMAL,
    LOW_CONFIDENCE,
    MIN_FULFILLED_QTY,
    QUALITY_ISSUE_BLOCK_NOTE,
    UNKNOWN_MARK,
    RateInputError,
    ReturnRateRequest,
    ReturnRateResult,
    TimeWindow,
)

_RATIO_PRECISION = 60


def _ratio(numerator: Decimal, denominator: Decimal) -> Decimal:
    """按高精度十进制计算比值，保留至少 60 位有效数字，不用浮点。"""
    with localcontext() as ctx:
        ctx.prec = _RATIO_PRECISION
        ctx.Emax, ctx.Emin = MAX_EMAX, MIN_EMIN
        ctx.rounding = ROUND_DOWN
        ctx.traps[Inexact] = ctx.traps[Rounded] = False
        return numerator / denominator


def _mismatch_reason(return_window: TimeWindow, fulfillment_window: TimeWindow) -> str:
    return (
        "口径不一致：退货窗口 "
        f"{return_window.start.isoformat()} 至 {return_window.end.isoformat()} "
        "与履约窗口 "
        f"{fulfillment_window.start.isoformat()} 至 {fulfillment_window.end.isoformat()} "
        "不一致，拒绝给出退货率，不以现有履约数作分母"
    )


def calculate_return_rate(request: ReturnRateRequest) -> ReturnRateResult:
    """按 FR-076 计算数量退货率、低置信标记与「未知」标注。

    - 窗口错位：提示口径不一致并拒绝计算，不以现有履约数作分母（ACC-505）。
    - 分母缺失或为 0、分子缺失：标「未知」，不补 0（C-04、ACC-037、ACC-504）。
    - 履约不足 30 件或适用退货期未满：标「低置信」（Q-032、ACC-504）；
      低样本不判质量问题（RET-002）。
    """
    if not isinstance(request, ReturnRateRequest):
        raise RateInputError("输入必须是 ReturnRateRequest")

    if request.return_window != request.fulfillment_window:
        return ReturnRateResult(
            sku=request.sku,
            style=request.style,
            size=request.size,
            batch=request.batch,
            site=request.site,
            window=None,
            return_window=request.return_window,
            fulfillment_window=request.fulfillment_window,
            returned_qty=request.returned_qty,
            fulfilled_qty=request.fulfilled_qty,
            return_rate=None,
            return_rate_display=None,
            return_rate_mark=UNKNOWN_MARK,
            confidence=UNKNOWN_MARK,
            low_confidence=False,
            unknown=True,
            window_mismatch=True,
            return_period_mature=None,
            observation_cutoff=request.observation_cutoff,
            reasons=(
                _mismatch_reason(request.return_window, request.fulfillment_window),
            ),
            notes=(),
        )

    window = request.return_window
    reasons: list[str] = []
    if request.fulfilled_qty is None:
        reasons.append(
            "分母缺失：缺少同口径履约件数，退货率标「未知」，不补 0（C-04）"
        )
    elif request.fulfilled_qty == 0:
        reasons.append(
            "履约件数为 0，无法计算退货率，标「未知」，不输出 0% 或无穷大"
        )
    if request.returned_qty is None:
        reasons.append("分子缺失：缺少退货件数，退货率标「未知」，不补 0（C-04）")

    if reasons:
        return ReturnRateResult(
            sku=request.sku,
            style=request.style,
            size=request.size,
            batch=request.batch,
            site=request.site,
            window=window,
            return_window=request.return_window,
            fulfillment_window=request.fulfillment_window,
            returned_qty=request.returned_qty,
            fulfilled_qty=request.fulfilled_qty,
            return_rate=None,
            return_rate_display=None,
            return_rate_mark=UNKNOWN_MARK,
            confidence=UNKNOWN_MARK,
            low_confidence=False,
            unknown=True,
            window_mismatch=False,
            return_period_mature=None,
            observation_cutoff=request.observation_cutoff,
            reasons=tuple(reasons),
            notes=(),
        )

    returned = request.returned_qty
    fulfilled = request.fulfilled_qty
    assert returned is not None and fulfilled is not None  # 已在上面排除

    numerator = Decimal(returned)
    denominator = Decimal(fulfilled)
    rate = _ratio(numerator, denominator)
    percent = ratio_percent(numerator, denominator)
    display = None if percent is None else display_percent(percent)

    notes: list[str] = []
    if request.observation_cutoff is None:
        mature: bool | None = None
        notes.append(
            "缺少观察截点，无法确认适用退货期是否已满，不能按已满判定，"
            f"标低置信，{QUALITY_ISSUE_BLOCK_NOTE}"
        )
    else:
        days = (
            request.observation_cutoff - request.fulfillment_window.end
        ).days
        mature = days >= request.return_period_days
        if not mature:
            notes.append(
                f"适用退货期未满：观察截点 {request.observation_cutoff.isoformat()} "
                f"距履约窗口结束日 {request.fulfillment_window.end.isoformat()} "
                f"为 {days} 天，不足 {request.return_period_days} 天退货期，"
                f"标低置信，{QUALITY_ISSUE_BLOCK_NOTE}"
            )

    sample_short = fulfilled < MIN_FULFILLED_QTY
    if sample_short:
        notes.append(
            f"履约件数 {fulfilled} 不足 {MIN_FULFILLED_QTY} 件，样本量不足，"
            f"标低置信，{QUALITY_ISSUE_BLOCK_NOTE}"
        )

    excess_returns = returned > fulfilled
    if excess_returns:
        notes.append(
            "退货件数超过履约件数，保留原始比值，请人工复核数量与口径，"
            f"标低置信，{QUALITY_ISSUE_BLOCK_NOTE}"
        )
    low_confidence = sample_short or mature is not True or excess_returns
    return ReturnRateResult(
        sku=request.sku,
        style=request.style,
        size=request.size,
        batch=request.batch,
        site=request.site,
        window=window,
        return_window=request.return_window,
        fulfillment_window=request.fulfillment_window,
        returned_qty=returned,
        fulfilled_qty=fulfilled,
        return_rate=rate,
        return_rate_display=display,
        return_rate_mark=None,
        confidence=LOW_CONFIDENCE if low_confidence else CONFIDENCE_NORMAL,
        low_confidence=low_confidence,
        unknown=False,
        window_mismatch=False,
        return_period_mature=mature,
        observation_cutoff=request.observation_cutoff,
        reasons=(),
        notes=tuple(notes),
    )
