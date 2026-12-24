"""单笔利润桥命令行入口（FR-043 / FR-044）。

用法（仓库根目录执行，PYTHONPATH 指向 src，例如 PowerShell 的
``$env:PYTHONPATH="src"``）::

    python -m finance.bridge <input.json> [--format json|text]

输入 JSON（只读，不写入任何外部系统）::

    {
      "as_of": "2026-09-01",
      "amounts": [
        {"name": "标价销售", "value": "1000", "currency": "USD", "source": "订单系统"},
        ...
        {"name": "商品成本", "value": "1400", "currency": "CNY", "source": "ERP"},
        ...
      ],
      "exchange_rate": {"rate": "7", "source": "订单保存汇率", "date": "2026-09-01"},
      "baseline_rate": "7",
      "definitions": [{"name": "管理费", "description": "..."}],
      "today_rate_config": {...},
      "future_rate_config": {...}
    }

金额必须写成十进制字符串（主单位，如 "1400"）或 {"cents": 整数}（原始分币整数，
如 140000 表示 1400.00）。JSON 数字（整数或浮点）会被拒绝，避免把 80 误当 0.80
或引入二进制浮点误差。金额为 null 时按业务缺项处理。
today_rate_config 与 future_rate_config 只作显式配置占位，
历史复算不读取它们。

退出码：0 计算完成（含关键成本缺失的 incomplete），2 业务停止或输入错误。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Sequence, TextIO

from finance.basis import AmountField, ExchangeRate, FieldDefinition

from .bridge import calculate_profit_bridge
from .model import BridgeResult
from .report import render_bridge_report


class CliInputError(ValueError):
    """命令行输入非法：拒绝并说明，不按 0 处理。"""


def _parse_amount(item: object) -> AmountField:
    if not isinstance(item, dict):
        raise CliInputError("amounts 每一项必须是对象")
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        raise CliInputError("金额缺少 name")
    currency = item.get("currency")
    if currency == "":
        currency = None
    if currency is not None and not isinstance(currency, str):
        raise CliInputError(f"金额 {name} 的 currency 必须是字符串或 null")
    source = item.get("source")
    if source is not None and not isinstance(source, str):
        raise CliInputError(f"金额 {name} 的 source 必须是字符串或 null")

    value = item.get("value")
    cents = item.get("cents")
    if (value is not None and cents is not None) or ("value" not in item and "cents" not in item):
        raise CliInputError(
            f"金额 {name} 必须且只能提供 value（十进制字符串）或 cents（分币整数）"
        )
    if cents is not None:
        if isinstance(cents, bool) or not isinstance(cents, int):
            raise CliInputError(f"金额 {name} 的 cents 必须是整数（分币）")
        raw: Any = cents
    else:
        if value is not None and not isinstance(value, str):
            raise CliInputError(
                f"金额 {name} 必须用十进制字符串（主单位）或 cents（分币整数）表示，"
                "不接受 JSON 数字以免分币/主单位混淆"
            )
        raw = value
    try:
        return AmountField(name, raw, currency, source)
    except (ValueError, TypeError) as exc:
        raise CliInputError(f"金额 {name} 无效：{exc}") from exc


def _parse_amounts(raw: object) -> list[AmountField]:
    if not isinstance(raw, list):
        raise CliInputError("amounts 必须是数组")
    return [_parse_amount(item) for item in raw]


def _parse_rate(raw: object, key: str) -> ExchangeRate | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise CliInputError(f"{key} 必须是对象或 null")
    if "rate" not in raw or raw["rate"] is None:
        raise CliInputError(f"{key} 缺少 rate")
    rate = raw["rate"]
    if isinstance(rate, (bool, float)):
        raise CliInputError(f"{key}.rate 不能是布尔值或浮点数")
    source = raw.get("source")
    day = raw.get("date", raw.get("as_of"))
    if source is not None and not isinstance(source, str):
        raise CliInputError(f"{key}.source 必须是字符串或 null")
    if day is not None and not isinstance(day, str):
        raise CliInputError(f"{key}.date 必须是字符串或 null")
    try:
        return ExchangeRate(rate, source, day)
    except (ValueError, TypeError) as exc:
        raise CliInputError(f"{key} 无效：{exc}") from exc


def _parse_definitions(raw: object) -> list[FieldDefinition]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CliInputError("definitions 必须是数组")
    definitions: list[FieldDefinition] = []
    for item in raw:
        if not isinstance(item, dict):
            raise CliInputError("definitions 每一项必须是对象")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise CliInputError("字段定义缺少 name")
        description = item.get("description", "")
        excluded = item.get("excluded_from", [])
        if excluded is None:
            excluded = []
        if not isinstance(description, str):
            raise CliInputError(f"字段定义 {name} 的 description 必须是字符串")
        if not isinstance(excluded, list) or not all(isinstance(x, str) for x in excluded):
            raise CliInputError(f"字段定义 {name} 的 excluded_from 必须是字符串数组")
        try:
            definitions.append(FieldDefinition(name, description, tuple(excluded)))
        except (ValueError, TypeError) as exc:
            raise CliInputError(f"字段定义无效：{exc}") from exc
    return definitions


def build_result(payload: object) -> BridgeResult:
    """从已解析的 JSON 对象构造并计算利润桥结果。"""
    if not isinstance(payload, dict):
        raise CliInputError("输入 JSON 顶层必须是对象")
    amounts = _parse_amounts(payload.get("amounts"))
    rate = _parse_rate(payload.get("exchange_rate"), "exchange_rate")
    today_rate = _parse_rate(payload.get("today_rate_config"), "today_rate_config")
    future_rate = _parse_rate(payload.get("future_rate_config"), "future_rate_config")
    definitions = _parse_definitions(payload.get("definitions"))
    as_of = payload.get("as_of")
    if as_of is not None and not isinstance(as_of, str):
        raise CliInputError("as_of 必须是 YYYY-MM-DD 字符串")
    baseline_rate = payload.get("baseline_rate")
    if isinstance(baseline_rate, (bool, float)):
        raise CliInputError("baseline_rate 不能是布尔值或浮点数")
    try:
        return calculate_profit_bridge(
            amounts,
            rate,
            baseline_rate=baseline_rate,
            as_of=as_of,
            order_currency=payload.get("order_currency"),
            definitions=definitions,
            today_rate_config=today_rate,
            future_rate_config=future_rate,
        )
    except (ValueError, TypeError) as exc:
        raise CliInputError(str(exc)) from exc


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


def run(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    parser = argparse.ArgumentParser(
        prog="python -m finance.bridge",
        description="单笔订单利润桥与历史汇率复算（只读，不产生外部写入）",
    )
    parser.add_argument("input", help="脱敏 JSON 输入文件路径；用 - 读取标准输入")
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="输出格式：text（人工可读，默认）或 json（机器比对）",
    )
    args = parser.parse_args(argv)
    try:
        payload = _load_payload(args.input)
        result = build_result(payload)
    except CliInputError as exc:
        print(f"输入错误：{exc}", file=err)
        return 2
    if args.format == "json":
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), file=out)
    else:
        print(render_bridge_report(result), file=out)
    return 2 if result.status == "stopped" else 0


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass
    return run(argv)
