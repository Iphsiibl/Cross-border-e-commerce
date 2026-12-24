"""ACC-316：按原单号与记录 ID 回溯原始订单 / 结算记录，CLI 输出含记录键与查询参数。

验收原文（specs/assets/FR-049.yaml）：
对 ACC-031 的每条差异，用原单号与原记录 ID 查询订单与结算明细能取回对应原始记录；
CLI 输出含记录键与查询参数。
"""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from finance.differences import build_difference_table, lookup_source_records
from finance.match import reconcile_snapshot

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = REPO_ROOT / "src"


def _run_cli(tmp_path, payload, *args, name="input.json"):
    path = tmp_path / name
    if payload is not None:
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


def _first_batch_payload():
    def key(order_no, transaction_type, currency, period):
        return {
            "order_no": order_no,
            "transaction_type": transaction_type,
            "currency": currency,
            "period": period,
        }

    return {
        "cutoff": "2026-09-30",
        "orders": [
            {
                "record_id": "ORD-1-S1",
                "detail_id": "S1",
                "expected_amount": "600",
                "rate_version": "fee-2026.09",
                **key("O1", "结算", "USD", "2026-09"),
            },
            {
                "record_id": "ORD-1-S2",
                "detail_id": "S2",
                "expected_amount": "300",
                "rate_version": "fee-2026.09",
                **key("O1", "结算", "USD", "2026-09"),
            },
            {
                "record_id": "ORD-2-R1",
                "expected_amount": "-100",
                **key("O2", "退款", "USD", "2026-09"),
            },
        ],
        "settlements": [
            {
                "record_id": "SET-1-S1",
                "detail_id": "S1",
                "amount": "600",
                "sign_semantics": "收",
                "rate_version": "fee-2026.09",
                **key("O1", "结算", "USD", "2026-09"),
            },
            {
                "record_id": "SET-1-S2",
                "detail_id": "S2",
                "amount": "280",
                "sign_semantics": "收",
                "rate_version": "fee-2026.09",
                **key("O1", "结算", "USD", "2026-09"),
            },
            {
                "record_id": "SET-2-R1",
                "amount": "115",
                "sign_semantics": "扣",
                **key("O2", "退款", "USD", "2026-09"),
            },
            {
                "record_id": "SET-X",
                "amount": "50",
                "sign_semantics": "收",
                "rate_version": "fee-2026.09",
                **key("O3", "结算", None, "2026-09"),
            },
            {
                "record_id": "SET-NO-ORDER",
                "amount": "10",
                "sign_semantics": "收",
                "rate_version": "fee-2026.09",
                **key("O9", "结算", "USD", "2026-09"),
            },
        ],
    }


def test_acc316_lookup_each_difference_returns_original_records(first_batch):
    snapshot, result = first_batch
    table = build_difference_table(result, snapshot)

    assert len(table.entries) == 2
    order_index = {record.record_id: record for record in snapshot.orders}
    settlement_index = {record.record_id: record for record in snapshot.settlements}
    for entry in table.entries:
        trace = lookup_source_records(
            snapshot,
            order_no=entry.source_order_no,
            record_id=entry.source_record_id,
        )
        assert trace.order == order_index[entry.order_record_id]
        assert trace.settlement == settlement_index[entry.settlement_record_id]
        assert trace.order.record_id == entry.order_record_id
        assert trace.settlement.record_id == entry.settlement_record_id
        assert trace.order.expected_amount == entry.expected
        assert trace.settlement.amount == abs(entry.actual)
        assert trace.query["order_no"] == entry.source_order_no
        assert trace.query["record_id"] == entry.source_record_id

        # 用配对中的订单明细 ID 查询也能取回同一对原始记录。
        via_order = lookup_source_records(
            snapshot,
            order_no=entry.source_order_no,
            record_id=entry.order_record_id,
        )
        assert via_order.order == trace.order
        assert via_order.settlement == trace.settlement

        data = trace.to_dict()
        assert data["order"]["record_id"] == entry.order_record_id
        assert data["settlement"]["record_id"] == entry.settlement_record_id
        assert data["query"]["order_record_id"] == entry.order_record_id
        assert data["query"]["settlement_record_id"] == entry.settlement_record_id


def test_acc316_lookup_rejects_missing_ambiguous_or_bad_input(
    make_order, make_settlement
):
    from finance.match import ReconciliationStore

    store = ReconciliationStore(
        [make_order("ORD-1", order_no="O1", expected_amount="100")],
        [make_settlement("SET-1", order_no="O1", amount="90")],
    )
    snapshot = store.create_snapshot("2026-09-30")

    with pytest.raises(ValueError):
        lookup_source_records(snapshot, order_no="", record_id="SET-1")
    with pytest.raises(ValueError):
        lookup_source_records(snapshot, order_no="O1", record_id=" ")
    with pytest.raises(TypeError):
        lookup_source_records("not-a-snapshot", order_no="O1", record_id="SET-1")
    with pytest.raises(LookupError):
        lookup_source_records(snapshot, order_no="O404", record_id="SET-1")
    with pytest.raises(LookupError):
        lookup_source_records(snapshot, order_no="O1", record_id="SET-404")
    # 未匹配记录不能当作差异来源回溯。
    with pytest.raises(LookupError):
        lookup_source_records(snapshot, order_no="O1", record_id="UNKNOWN")

    ambiguous_orders = [
        make_order("DUP", order_no="O1", expected_amount="100", detail_id="D1"),
        make_order("DUP", order_no="O1", expected_amount="200", detail_id="D2"),
    ]
    ambiguous_settlements = [
        make_settlement("SET-1", order_no="O1", amount="100", detail_id="D1"),
        make_settlement("SET-2", order_no="O1", amount="200", detail_id="D2"),
    ]
    ambiguous_snapshot = ReconciliationStore(
        ambiguous_orders, ambiguous_settlements
    ).create_snapshot("2026-09-30")
    with pytest.raises(LookupError):
        lookup_source_records(ambiguous_snapshot, order_no="O1", record_id="DUP")


def test_acc316_lookup_stopped_snapshot_raises(make_order, make_settlement):
    from finance.match import ReconciliationStore

    snapshot = ReconciliationStore(
        [make_order("ORD-1", expected_amount="100")],
        [make_settlement("SET-1", amount="90", sign_semantics=None)],
    ).create_snapshot("2026-09-30")
    assert reconcile_snapshot(snapshot).status == "stopped"
    with pytest.raises(LookupError):
        lookup_source_records(snapshot, order_no="O1", record_id="SET-1")


def test_acc316_cli_json_contains_record_keys_and_query_params_and_roundtrips_lookup(
    tmp_path,
):
    completed = _run_cli(tmp_path, _first_batch_payload(), "--format", "json")
    assert completed.returncode == 0, completed.stderr
    assert not completed.stderr
    data = json.loads(completed.stdout)
    assert data["status"] == "reconciled"
    assert len(data["differences"]) == 2
    assert [row["source_order_no"] for row in data["differences"]] == ["O1", "O2"]

    for row in data["differences"]:
        assert row["source_order_no"]
        assert row["source_record_id"]
        assert row["order_record_id"]
        assert row["settlement_record_id"]
        assert row["record_key"] == f"{row['source_order_no']}/{row['source_record_id']}"
        query = row["query"]
        assert query == {
            "order_no": row["source_order_no"],
            "record_id": row["source_record_id"],
            "order_record_id": row["order_record_id"],
            "settlement_record_id": row["settlement_record_id"],
        }
        assert row["query_string"].startswith(
            f"order_no={row['source_order_no']}&record_id={row['source_record_id']}"
        )
        references = row["evidence_source"]["references"]
        assert f"order:{row['source_order_no']}/{row['order_record_id']}" in references
        assert (
            f"settlement:{row['source_order_no']}/{row['settlement_record_id']}"
            in references
        )

        lookup = _run_cli(
            tmp_path,
            _first_batch_payload(),
            "--lookup",
            "--order-no",
            query["order_no"],
            "--record-id",
            query["record_id"],
            "--format",
            "json",
            name="lookup.json",
        )
        assert lookup.returncode == 0, lookup.stderr
        trace = json.loads(lookup.stdout)
        assert trace["order"]["record_id"] == row["order_record_id"]
        assert trace["settlement"]["record_id"] == row["settlement_record_id"]
        assert trace["query"]["order_no"] == row["source_order_no"]
        assert trace["query"]["record_id"] == row["source_record_id"]
        assert trace["order"]["expected_amount"] == row["expected"]
        assert trace["settlement"]["amount_cents"] == abs(row["actual_cents"])


def test_acc316_cli_text_output_includes_record_key_and_query_params(tmp_path):
    completed = _run_cli(tmp_path, _first_batch_payload(), "--format", "text")
    assert completed.returncode == 0, completed.stderr
    stdout = completed.stdout
    assert "None" not in stdout
    assert "O1" in stdout and "SET-1-S2" in stdout
    assert "ORD-1-S2" in stdout
    assert "记录键" in stdout
    assert "查询参数" in stdout
    assert (
        "order_no=O1&record_id=SET-1-S2&order_record_id=ORD-1-S2&settlement_record_id=SET-1-S2"
        in stdout
    )
    assert "待核对" in stdout
    assert "fee-2026.09" in stdout


def test_acc316_cli_errors_are_readable_without_traceback(tmp_path):
    missing = _run_cli(tmp_path, None, name="missing.json")
    assert missing.returncode == 2
    assert missing.stdout == ""
    assert "输入错误" in missing.stderr
    assert "Traceback" not in missing.stderr

    # JSON 数字金额被拒绝，避免分币 / 主单位混淆。
    payload = _first_batch_payload()
    payload["orders"][0]["expected_amount"] = 600
    bad_amount = _run_cli(tmp_path, payload, "--format", "json")
    assert bad_amount.returncode == 2
    assert "输入错误" in bad_amount.stderr
    assert "字符串" in bad_amount.stderr or "cents" in bad_amount.stderr
    assert "Traceback" not in bad_amount.stderr

    bad_cutoff = _first_batch_payload()
    bad_cutoff["cutoff"] = "2026/09/30"
    invalid_date = _run_cli(tmp_path, bad_cutoff, "--format", "json")
    assert invalid_date.returncode == 2
    assert "输入错误" in invalid_date.stderr
    assert "Traceback" not in invalid_date.stderr

    no_flags = _run_cli(
        tmp_path, _first_batch_payload(), "--lookup", "--format", "json"
    )
    assert no_flags.returncode == 2
    assert "输入错误" in no_flags.stderr

    unknown = _run_cli(
        tmp_path,
        _first_batch_payload(),
        "--lookup",
        "--order-no",
        "O404",
        "--record-id",
        "SET-404",
        "--format",
        "json",
    )
    assert unknown.returncode == 2
    assert unknown.stdout == ""
    assert "查询错误" in unknown.stderr
    assert "Traceback" not in unknown.stderr


def test_acc316_cli_lookup_text_output(tmp_path):
    completed = _run_cli(
        tmp_path,
        _first_batch_payload(),
        "--lookup",
        "--order-no",
        "O1",
        "--record-id",
        "SET-1-S2",
        "--format",
        "text",
    )
    assert completed.returncode == 0, completed.stderr
    stdout = completed.stdout
    assert "None" not in stdout
    assert "ORD-1-S2" in stdout and "SET-1-S2" in stdout
    assert "300.00" in stdout and "280.00" in stdout
    assert "查询参数" in stdout


def test_review_stopped_cli_has_no_differences_and_exits_two(tmp_path):
    payload = _first_batch_payload()
    payload["settlements"][0]["sign_semantics"] = None
    completed = _run_cli(tmp_path, payload, "--format", "json")
    assert completed.returncode == 2
    data = json.loads(completed.stdout)
    assert data["status"] == "stopped"
    assert data["stop_reasons"]
    assert data["differences"] == []
