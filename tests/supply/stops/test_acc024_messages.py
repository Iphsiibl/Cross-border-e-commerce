"""T-303 ACC-024：六类停止输出可读说明，不泄露内部信息，也不给减量建议。

依据：specs/assets/FR-020.yaml、specs/index.yaml T-303、
S-001 §8.2.2 FR-020、§11.3 L3024（不暴露堆栈、内部配置、密钥）、
ACC-024。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from stop_support import (
    OBSERVATION,
    SKU,
    budget_conflict_input,
    invalid_carton_input,
    missing_sales_input,
    negative_inventory_input,
    no_compliant_supplier_input,
    valid_stop_input,
)
from supply.dedup import Draft
from supply.stops import SupplierCandidate, detect_stops

SECRET_MARKERS = (
    "TEST_SECRET",
    "Traceback",
    'File "',
    "Traceback (most recent call last)",
    "token=",
    "password=",
    "api_key",
    "SECRET_KEY",
)


def assert_readable_message(
    result,
    *,
    expected_fragments: tuple[str, ...],
) -> None:
    assert isinstance(result.message, str) and result.message.strip()
    message = result.message
    for fragment in expected_fragments:
        assert fragment in message, f"停止说明缺少可读项 {fragment!r}: {message!r}"
    for forbidden in SECRET_MARKERS:
        assert forbidden not in message, f"停止说明泄露或包含禁止内容 {forbidden!r}"
    assert "\n" not in message


def test_acc024_missing_sales_message_names_missing_item():
    result = detect_stops(missing_sales_input())
    assert_readable_message(
        result,
        expected_fragments=("销量", "销量窗口", "missing_sales"),
    )


def test_acc024_negative_inventory_message_names_conflict_item():
    result = detect_stops(negative_inventory_input())
    assert_readable_message(
        result,
        expected_fragments=("库存", "on_hand", "-1", "negative_inventory"),
    )


def test_acc024_invalid_carton_message_names_conflict_item():
    result = detect_stops(invalid_carton_input())
    assert_readable_message(
        result,
        expected_fragments=("箱规", "0", "invalid_carton"),
    )


def test_acc024_budget_conflict_message_names_items_without_reduced_quantity():
    """货值 600000、预算 500000、建议量 240：说明不得出现按预算折算的 200。"""
    result = detect_stops(budget_conflict_input())
    assert_readable_message(
        result,
        expected_fragments=("货值", "预算", "600000", "500000", "budget_conflict"),
    )
    assert "不自动减量" in result.message
    assert "200" not in result.message
    # 建议量保持计算值 240，不变。
    assert result.suggested_qty == 240
    assert not hasattr(result, "reduced_qty")
    assert not hasattr(result, "adjusted_qty")


def test_acc024_idempotency_message_names_conflict_without_leaking_key_sku_scope():
    secret_existing = Draft(
        draft_id="D1",
        idempotency_key="KEY_TEST_SECRET",
        sku="SKU_TEST_SECRET",
        observation_date=OBSERVATION,
        scope="SCOPE_TEST_SECRET",
        quantity=240,
    )
    result = detect_stops(
        valid_stop_input(
            suggested_qty=230,
            existing_draft=secret_existing,
            idempotency_key="KEY_TEST_SECRET",
            sku="SKU_TEST_SECRET",
            scope="SCOPE_TEST_SECRET",
            cargo_value_cny=Decimal("4600"),
        )
    )

    assert result.stop_reason == "idempotency_conflict"
    assert_readable_message(
        result,
        expected_fragments=("幂等键", "草稿", "D1", "240", "230", "idempotency_conflict"),
    )
    assert "TEST_SECRET" not in result.message


def test_acc024_idempotency_message_hides_secret_draft_id():
    result = detect_stops(
        valid_stop_input(
            suggested_qty=230,
            existing_draft=Draft(
                draft_id="DRAFT_TEST_SECRET",
                idempotency_key="K1",
                sku=SKU,
                observation_date=OBSERVATION,
                scope="US-FC",
                quantity=240,
            ),
            cargo_value_cny=Decimal("4600"),
        )
    )
    assert result.stop_reason == "idempotency_conflict"
    assert "TEST_SECRET" not in result.message
    assert "240" in result.message and "230" in result.message


def test_acc024_no_compliant_supplier_message_names_compliance_without_ids():
    result = detect_stops(
        valid_stop_input(
            candidate_suppliers=(
                SupplierCandidate(supplier_id="SUP_TEST_SECRET", compliance="PENDING_TEST_SECRET"),
                SupplierCandidate(supplier_id="SUP-OTHER_SECRET", compliance="blocked"),
            ),
            suggested_qty=240,
        )
    )
    assert_readable_message(
        result,
        expected_fragments=("供应商", "compliance", "ok", "no_compliant_supplier"),
    )
    assert "TEST_SECRET" not in result.message


@pytest.mark.parametrize(
    "payload_factory",
    [
        missing_sales_input,
        negative_inventory_input,
        invalid_carton_input,
        budget_conflict_input,
        no_compliant_supplier_input,
    ],
)
def test_acc024_no_stack_or_secret_in_any_stop_message(payload_factory):
    result = detect_stops(payload_factory())
    assert result.message and "Traceback" not in result.message
    assert "TEST_SECRET" not in result.message
