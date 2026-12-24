"""差异表命令行入口（FR-049 / FR-050 / T-105）。

用法（仓库根目录执行，PYTHONPATH 指向 src）::

    python -m finance.differences <input.json> [--format text|json]
    python -m finance.differences <input.json> --lookup --order-no O1 --record-id SET-1-S2 [--format text|json]

输入 JSON（只读）::

    {
      "cutoff": "2026-09-30",
      "orders": [
        {"record_id": "ORD-1-S1", "order_no": "O1", "transaction_type": "结算",
         "currency": "USD", "period": "2026-09", "expected_amount": "600",
         "rate_version": "fee-2026.09", "detail_id": "S1"},
        ...
      ],
      "settlements": [
        {"record_id": "SET-1-S1", "order_no": "O1", "transaction_type": "结算",
         "currency": "USD", "period": "2026-09", "amount": "600",
         "sign_semantics": "收", "rate_version": "fee-2026.09", "detail_id": "S1"},
        ...
      ],
      "metadata": [
        {"order_no": "O1", "record_id": "SET-1-S2", "impact_amount": "500",
         "evidence_completeness": 80, "deadline": "2026-10-01",
         "confidence": "0.98", "confidence_basis": "..."}
      ],
      "missing_costs": {"O2": ["商品成本"]}
    }

金额必须写成十进制字符串（主单位）或 {"cents": 整数}（分币），拒绝 JSON 数字。
差异表输出含每条差异的记录键与查询参数；--lookup 按原单号与原记录 ID 回溯原始记录。
退出码：0 正常（含无差异），2 输入错误 / 查询失败 / 对账停止。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Sequence, TextIO

from finance.match import (
    OrderDetail,
    ReconciliationStore,
    SettlementDetail,
    reconcile_snapshot,
)

from .model import DifferenceMetadata
from .report import render_difference_table, render_trace
from .table import build_difference_table
from .trace import lookup_source_records


class CliInputError(ValueError):
    """命令行输入非法：拒绝并说明，不按 0 处理。"""


def _load_payload(path: str) -> object:
    try:
        if path == "-":
            text = sys.stdin.read()
        else:
            text = Path(path).read_text(encoding="utf-8")
        return json.loads(text)
    except OSError as exc:
        raise CliInputError(f"无法读取输入文件：{exc}") from exc
    except UnicodeError as exc:
        raise CliInputError("输入文件须使用 UTF-8 编码") from exc
    except json.JSONDecodeError as exc:
        raise CliInputError(f"输入 JSON 解析失败：{exc}") from exc
    except (ValueError, RecursionError) as exc:
        raise CliInputError("输入 JSON 超出可解析的数值或嵌套范围") from exc


def _parse_amount_field(value: object, label: str) -> Any:
    if isinstance(value, dict):
        if "cents" not in value:
            raise CliInputError(
                f"{label} 必须用十进制字符串（主单位）或 {{\"cents\": 分币整数}} 表示"
            )
        cents = value["cents"]
        if isinstance(cents, bool) or not isinstance(cents, int):
            raise CliInputError(f"{label} 的 cents 必须是整数（分币）")
        return cents
    if isinstance(value, str):
        return value
    raise CliInputError(
        f"{label} 必须用十进制字符串（主单位）或 {{\"cents\": 分币整数}} 表示，"
        "不接受 JSON 数字以免分币/主单位混淆"
    )


def _require_dict(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CliInputError(f"{label} 必须是对象")
    return value


def _parse_orders(raw: object) -> list[OrderDetail]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CliInputError("orders 必须是数组")
    orders: list[OrderDetail] = []
    for index, item in enumerate(raw):
        data = _require_dict(item, f"orders[{index}]")
        amount = _parse_amount_field(
            data.get("expected_amount"), f"orders[{index}].expected_amount"
        )
        try:
            orders.append(
                OrderDetail(
                    data.get("record_id"),
                    order_no=data.get("order_no"),
                    transaction_type=data.get("transaction_type"),
                    currency=data.get("currency"),
                    period=data.get("period"),
                    expected_amount=amount,
                    rate_version=data.get("rate_version"),
                    detail_id=data.get("detail_id"),
                    rate_evidence=data.get("rate_evidence"),
                )
            )
        except (ValueError, TypeError) as exc:
            raise CliInputError(f"orders[{index}] 无效：{exc}") from exc
    return orders


def _parse_settlements(raw: object) -> list[SettlementDetail]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CliInputError("settlements 必须是数组")
    settlements: list[SettlementDetail] = []
    for index, item in enumerate(raw):
        data = _require_dict(item, f"settlements[{index}]")
        amount = _parse_amount_field(data.get("amount"), f"settlements[{index}].amount")
        try:
            settlements.append(
                SettlementDetail(
                    data.get("record_id"),
                    order_no=data.get("order_no"),
                    transaction_type=data.get("transaction_type"),
                    currency=data.get("currency"),
                    period=data.get("period"),
                    amount=amount,
                    sign_semantics=data.get("sign_semantics"),
                    rate_version=data.get("rate_version"),
                    detail_id=data.get("detail_id"),
                    rate_evidence=data.get("rate_evidence"),
                )
            )
        except (ValueError, TypeError) as exc:
            raise CliInputError(f"settlements[{index}] 无效：{exc}") from exc
    return settlements


def _parse_metadata(raw: object) -> list[DifferenceMetadata]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CliInputError("metadata 必须是数组")
    parsed: list[DifferenceMetadata] = []
    for index, item in enumerate(raw):
        data = _require_dict(item, f"metadata[{index}]")
        impact = data.get("impact_amount")
        if impact is not None:
            impact = _parse_amount_field(impact, f"metadata[{index}].impact_amount")
        confidence = data.get("confidence")
        if confidence is not None and not isinstance(confidence, str):
            raise CliInputError(
                f"metadata[{index}].confidence 必须用十进制字符串（如 \"0.98\"）或 null 表示"
            )
        completeness = data.get("evidence_completeness")
        if completeness is not None and (
            isinstance(completeness, bool) or not isinstance(completeness, int)
        ):
            raise CliInputError(f"metadata[{index}].evidence_completeness 必须是整数或 null")
        try:
            parsed.append(
                DifferenceMetadata(
                    order_no=data.get("order_no"),
                    record_id=data.get("record_id"),
                    impact_amount=impact,
                    evidence_completeness=completeness,
                    deadline=data.get("deadline"),
                    confidence=confidence,
                    confidence_basis=data.get("confidence_basis"),
                    confirmed_cause=data.get("confirmed_cause"),
                    confirmed_by=data.get("confirmed_by"),
                    hypothesis=data.get("hypothesis"),
                    next_evidence=data.get("next_evidence"),
                )
            )
        except (ValueError, TypeError) as exc:
            raise CliInputError(f"metadata[{index}] 无效：{exc}") from exc
    return parsed


def _parse_missing_costs(raw: object) -> dict[str, tuple[str, ...]] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise CliInputError("missing_costs 必须是订单号到缺明细项数组的对象")
    missing: dict[str, tuple[str, ...]] = {}
    for order_no, items in raw.items():
        if not isinstance(order_no, str) or not order_no.strip():
            raise CliInputError("missing_costs 的订单号必须是非空字符串")
        if not isinstance(items, list) or not all(
            isinstance(item, str) and item.strip() for item in items
        ):
            raise CliInputError(f"missing_costs[{order_no}] 必须是非空字符串数组")
        missing[order_no] = tuple(items)
    return missing


def _parse_payload(payload: object):
    data = _require_dict(payload, "输入 JSON 顶层")
    cutoff = data.get("cutoff")
    if not isinstance(cutoff, str) or not cutoff.strip():
        raise CliInputError("cutoff 必须是 YYYY-MM-DD 字符串")
    orders = _parse_orders(data.get("orders"))
    settlements = _parse_settlements(data.get("settlements"))
    metadata = _parse_metadata(data.get("metadata"))
    missing_costs = _parse_missing_costs(data.get("missing_costs"))
    return orders, settlements, cutoff, metadata, missing_costs


def run(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    parser = argparse.ArgumentParser(
        prog="python -m finance.differences",
        description="生成可回溯的有序差异表，或按原单号与原记录 ID 回溯原始记录（只读）",
    )
    parser.add_argument("input", help="脱敏 JSON 输入文件路径；用 - 读取标准输入")
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="输出格式：text（人工可读，默认）或 json（机器比对）",
    )
    parser.add_argument(
        "--lookup",
        action="store_true",
        help="按原单号与记录 ID 回溯原始订单明细与结算明细",
    )
    parser.add_argument("--order-no", help="回溯查询的原单号（需配合 --lookup）")
    parser.add_argument("--record-id", help="回溯查询的原记录 ID（需配合 --lookup）")
    args = parser.parse_args(argv)

    if args.lookup:
        if not args.order_no or not args.record_id:
            print(
                "输入错误：--lookup 需要同时提供 --order-no 与 --record-id",
                file=err,
            )
            return 2
    elif args.order_no is not None or args.record_id is not None:
        print("输入错误：--order-no 与 --record-id 只能与 --lookup 一起使用", file=err)
        return 2

    try:
        payload = _load_payload(args.input)
        orders, settlements, cutoff, metadata, missing_costs = _parse_payload(payload)
        try:
            store = ReconciliationStore(orders, settlements)
            snapshot = store.create_snapshot(cutoff)
        except (ValueError, TypeError) as exc:
            raise CliInputError(str(exc)) from exc

        if args.lookup:
            trace = lookup_source_records(
                snapshot,
                order_no=args.order_no,
                record_id=args.record_id,
            )
            if args.format == "json":
                print(
                    json.dumps(trace.to_dict(), ensure_ascii=False, indent=2), file=out
                )
            else:
                print(render_trace(trace), file=out)
            return 0

        result = reconcile_snapshot(snapshot)
        table = build_difference_table(
            result,
            snapshot,
            metadata=metadata,
            missing_costs=missing_costs,
        )
    except CliInputError as exc:
        print(f"输入错误：{exc}", file=err)
        return 2
    except LookupError as exc:
        print(f"查询错误：{exc}", file=err)
        return 2
    except (ValueError, TypeError) as exc:
        print(f"输入错误：{exc}", file=err)
        return 2

    if args.format == "json":
        print(json.dumps(table.to_dict(), ensure_ascii=False, indent=2), file=out)
    else:
        print(render_difference_table(table), file=out)
    return 2 if table.status == "stopped" else 0


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass
    return run(argv)
