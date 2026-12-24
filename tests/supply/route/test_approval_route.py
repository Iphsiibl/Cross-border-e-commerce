"""T-304 标注建议审批路由的自动化测试（FR-023，ACC-211）。

依据：specs/assets/FR-023.yaml、specs/index.yaml T-304、
docs/requirements/open-questions.md 的 Q-007/Q-022/Q-023/Q-031/Q-039、
docs/architecture/decisions/0002-money-contract.md。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP

import pytest

from supply.route import (
    ApprovalRoute,
    ROUTE_POLICY_VERSION,
    decide_approval_route,
)

AUTO = ApprovalRoute.AUTO
APPROVAL = ApprovalRoute.APPROVAL
MULTI_APPROVAL = ApprovalRoute.MULTI_APPROVAL


# ---------------------------------------------------------------------------
# ACC-211 主断言
# ---------------------------------------------------------------------------


def test_acc211_low_tier_below_10000_is_auto():
    """货值 9999.99 返回 auto。"""
    decision = decide_approval_route(Decimal("9999.99"))
    assert decision is not None
    assert decision.route is AUTO


def test_acc211_boundaries_10000_and_500000_are_approval():
    """货值 10000 与 500000 返回 approval（Q-023：界点含两端归中档）。"""
    assert decide_approval_route(Decimal("10000")).route is APPROVAL
    assert decide_approval_route(Decimal("500000")).route is APPROVAL


def test_acc211_above_500000_is_multi_approval():
    """货值 500000.01 返回 multi_approval。"""
    assert decide_approval_route(Decimal("500000.01")).route is MULTI_APPROVAL


def test_acc211_4800_is_auto_per_q039():
    """货值 4800 按 Q-039/D-004 返回 auto（§15.1.2.2 示例偏差不沿用）。"""
    assert decide_approval_route(Decimal("4800")).route is AUTO


def test_acc211_9999_995_not_routed_by_display_rounding():
    """货值 9999.995 不因展示舍入为 10000.00 而归中档（Q-031：阈值用未舍入值比较）。"""
    value = Decimal("9999.995")
    # 先确认示例前提成立：ROUND_HALF_UP 两位展示确实会显示 10000.00。
    assert value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("10000.00")
    decision = decide_approval_route(value)
    assert decision is not None
    assert decision.route is AUTO


# ---------------------------------------------------------------------------
# Q-023：两界点及各自上下 0.01 元
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("9999.99"), AUTO),
        (Decimal("10000.01"), APPROVAL),
        (Decimal("499999.99"), APPROVAL),
        (Decimal("500000.01"), MULTI_APPROVAL),
    ],
)
def test_threshold_edges_by_001_cny(value: Decimal, expected: ApprovalRoute) -> None:
    assert decide_approval_route(value).route is expected


def test_500000_004_displayed_as_500000_00_stays_multi_approval():
    """展示舍入为 500000.00 的 500000.004 按原值仍归 multi_approval。"""
    value = Decimal("500000.004")
    assert value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("500000.00")
    assert decide_approval_route(value).route is MULTI_APPROVAL


# ---------------------------------------------------------------------------
# 正常路径补充：零货值、大额、整型与十进制文本输入
# ---------------------------------------------------------------------------


def test_zero_cargo_value_is_auto():
    """零缺口建议的货值为 0，属于低档，不是缺失或负值。"""
    assert decide_approval_route(Decimal("0")).route is AUTO


def test_large_values_are_multi_approval():
    assert decide_approval_route(Decimal("1000000")).route is MULTI_APPROVAL


def test_integer_input_is_accepted_exactly():
    assert decide_approval_route(9999).route is AUTO
    assert decide_approval_route(10000).route is APPROVAL
    assert decide_approval_route(500001).route is MULTI_APPROVAL


def test_decimal_text_input_is_accepted_exactly():
    assert decide_approval_route("10000.00").route is APPROVAL
    assert decide_approval_route("9999.995").route is AUTO


# ---------------------------------------------------------------------------
# 失败与异常边界：缺失、负值、非有限、无法解析的文本（交由 FR-020 停止）
# ---------------------------------------------------------------------------


def test_missing_value_returns_none():
    """FR-023：货值缺失时不给出路由，交由 FR-020 停止。"""
    assert decide_approval_route(None) is None


@pytest.mark.parametrize("value", [Decimal("-0.01"), Decimal("-1"), Decimal("-500000")])
def test_negative_value_returns_none(value: Decimal) -> None:
    """FR-023：货值为负时不给出路由。"""
    assert decide_approval_route(value) is None


def test_non_finite_decimal_returns_none():
    assert decide_approval_route(Decimal("NaN")) is None
    assert decide_approval_route(Decimal("Infinity")) is None
    assert decide_approval_route(Decimal("-Infinity")) is None


@pytest.mark.parametrize("text", ["", "abc", "1O00", "1 000"])
def test_unparsable_text_returns_none(text: str) -> None:
    """无法解析为十进制金额的文本视为货值缺失，不给出路由。"""
    assert decide_approval_route(text) is None


def test_float_input_is_rejected():
    """ADR-0002：禁止从浮点构造金额，浮点输入属于调用方错误，直接拒绝。"""
    with pytest.raises(TypeError):
        decide_approval_route(9999.99)


def test_bool_input_is_rejected():
    """bool 是 int 的子类，作为货值属于调用方错误，直接拒绝。"""
    with pytest.raises(TypeError):
        decide_approval_route(True)


# ---------------------------------------------------------------------------
# 版本记录（Q-007、Q-023：档位首版固定并记录版本，调整随 FR-039）
# ---------------------------------------------------------------------------


def test_route_policy_version_is_fixed_and_recorded():
    assert ROUTE_POLICY_VERSION == "supply_route_v1.0"
    decision = decide_approval_route(Decimal("4800"))
    assert decision is not None
    assert decision.policy_version == ROUTE_POLICY_VERSION


def test_decision_keeps_original_value_and_wire_strings():
    """结果保留原始货值，路由输出值为对外字符串（L1229）。"""
    decision = decide_approval_route(Decimal("4800.00"))
    assert decision is not None
    assert decision.cargo_value_cny == Decimal("4800.00")
    assert decision.route == "auto"
    assert ApprovalRoute.APPROVAL == "approval"
    assert ApprovalRoute.MULTI_APPROVAL == "multi_approval"


# ---------------------------------------------------------------------------
# 并发与副作用：只读标注（FR-023【并发与副作用】）
# ---------------------------------------------------------------------------


def test_concurrent_calls_are_consistent_and_readonly():
    """多线程同时发起标注，结果一致且不产生共享状态污染。"""
    cases = [
        (Decimal("9999.99"), AUTO),
        (Decimal("10000"), APPROVAL),
        (Decimal("500000"), APPROVAL),
        (Decimal("500000.01"), MULTI_APPROVAL),
        (Decimal("4800"), AUTO),
        (None, None),
    ]
    jobs = cases * 4
    barrier = threading.Barrier(len(jobs))

    def worker(job):
        value, expected = job
        barrier.wait()
        results = [decide_approval_route(value) for _ in range(10)]
        routes = [None if r is None else r.route for r in results]
        return routes == [expected] * 10

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        outcomes = list(pool.map(worker, jobs))
    assert outcomes == [True] * len(jobs)


def test_input_decimal_is_not_mutated():
    """只读标注：输入的 Decimal 原值不被修改。"""
    value = Decimal("9999.995")
    decide_approval_route(value)
    assert value == Decimal("9999.995")
