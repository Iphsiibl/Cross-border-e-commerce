"""ACC-319：无依据置信度标注且不参与排序，排序始终先看金额影响。

验收原文（specs/assets/FR-050.yaml）：
为金额 1 USD 的差异填入置信度 0.98、金额 10000 USD 的差异不填置信度，
排序仍以 10000 在前，且 0.98 无依据时输出中标注「置信度无依据，不参与排序」。
"""

from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys

from finance.differences import (
    UNGROUNDED_CONFIDENCE_MARK,
    DifferenceMetadata,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = REPO_ROOT / "src"


def _two_impact_orders(make_order, make_settlement):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="0"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="101"),
        make_settlement("SET-2", order_no="O2", amount="10000"),
    ]
    return orders, settlements


def test_acc319_ungrounded_confidence_is_marked_and_does_not_change_order(
    make_order, make_settlement, build_scenario
):
    orders, settlements = _two_impact_orders(make_order, make_settlement)
    metadata = (
        DifferenceMetadata(
            order_no="O1",
            record_id="SET-1",
            confidence=Decimal("0.98"),
        ),
    )
    snapshot, result, table = build_scenario(orders, settlements, metadata=metadata)

    assert UNGROUNDED_CONFIDENCE_MARK == "置信度无依据，不参与排序"
    assert [entry.source_order_no for entry in table.entries] == ["O2", "O1"]
    high_amount, low_amount = table.entries
    assert high_amount.source_order_no == "O2"
    assert high_amount.confidence is None
    assert high_amount.confidence_note is None

    assert low_amount.source_order_no == "O1"
    assert low_amount.confidence == Decimal("0.98")
    assert low_amount.confidence_basis is None
    assert low_amount.confidence_note == UNGROUNDED_CONFIDENCE_MARK
    data = low_amount.to_dict()
    assert data["confidence"] == "0.98"
    assert data["confidence_basis"] is None
    assert data["confidence_note"] == UNGROUNDED_CONFIDENCE_MARK
    dumped = json.dumps(table.to_dict(), ensure_ascii=False)
    assert UNGROUNDED_CONFIDENCE_MARK in dumped
    assert dumped.index("O2") < dumped.index("O1")


def test_acc319_grounded_confidence_still_does_not_change_order(
    make_order, make_settlement, build_scenario
):
    orders, settlements = _two_impact_orders(make_order, make_settlement)
    metadata = (
        DifferenceMetadata(
            order_no="O1",
            record_id="SET-1",
            confidence="0.98",
            confidence_basis="支付网关流水逐笔核对一致",
        ),
    )
    snapshot, result, table = build_scenario(orders, settlements, metadata=metadata)
    assert [entry.source_order_no for entry in table.entries] == ["O2", "O1"]
    low = table.entries[1]
    assert low.confidence == Decimal("0.98")
    assert low.confidence_basis == "支付网关流水逐笔核对一致"
    assert low.confidence_note is None
    assert low.to_dict()["confidence_basis"] == "支付网关流水逐笔核对一致"


def test_confidence_never_breaks_ties_between_equal_impact_evidence_deadline(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="200"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="600"),
        make_settlement("SET-2", order_no="O2", amount="700"),
    ]
    metadata = (
        DifferenceMetadata(
            order_no="O1",
            record_id="SET-1",
            evidence_completeness=70,
            deadline="2026-10-01",
            confidence="0.10",
            confidence_basis="样例依据 A",
        ),
        DifferenceMetadata(
            order_no="O2",
            record_id="SET-2",
            evidence_completeness=70,
            deadline="2026-10-01",
            confidence="0.99",
            confidence_basis="样例依据 B",
        ),
    )
    snapshot, result, table = build_scenario(orders, settlements, metadata=metadata)
    assert [entry.source_order_no for entry in table.entries] == ["O1", "O2"]


def _run_cli(tmp_path, payload, *args):
    path = tmp_path / "confidence.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "finance.differences", str(path), *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def _confidence_payload():
    def key(order_no):
        return {
            "order_no": order_no,
            "transaction_type": "结算",
            "currency": "USD",
            "period": "2026-09",
        }

    return {
        "cutoff": "2026-09-30",
        "orders": [
            {
                "record_id": "ORD-1",
                "expected_amount": "100",
                "rate_version": "fee-v1",
                **key("O1"),
            },
            {
                "record_id": "ORD-2",
                "expected_amount": "0",
                "rate_version": "fee-v1",
                **key("O2"),
            },
        ],
        "settlements": [
            {
                "record_id": "SET-1",
                "amount": "101",
                "sign_semantics": "收",
                "rate_version": "fee-v1",
                **key("O1"),
            },
            {
                "record_id": "SET-2",
                "amount": "10000",
                "sign_semantics": "收",
                "rate_version": "fee-v1",
                **key("O2"),
            },
        ],
        "metadata": [
            {
                "order_no": "O1",
                "record_id": "SET-1",
                "confidence": "0.98",
            }
        ],
    }


def test_acc319_cli_outputs_ungrounded_confidence_mark_and_keeps_order(tmp_path):
    completed = _run_cli(tmp_path, _confidence_payload(), "--format", "json")
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    assert [row["source_order_no"] for row in data["differences"]] == ["O2", "O1"]
    low = data["differences"][1]
    assert low["confidence"] == "0.98"
    assert low["confidence_note"] == UNGROUNDED_CONFIDENCE_MARK

    text = _run_cli(tmp_path, _confidence_payload(), "--format", "text")
    assert text.returncode == 0, text.stderr
    assert UNGROUNDED_CONFIDENCE_MARK in text.stdout
    assert text.stdout.index("O2") < text.stdout.index("O1")
    assert "None" not in text.stdout
