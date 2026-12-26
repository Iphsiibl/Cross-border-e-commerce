"""离线生成合成账期 A 与空白模板。不读取业务数据。"""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path

from openpyxl import Workbook

from .files import FIELDS, FileError

# 此处只存初始独立输入，不从利润或预期推导实际结算。
_ROWS = {
    "orders": [
        ("O1-001", "US-01", "O1", "001", "A-01", None, "2026-11-10", "1", "USD", "1000", "50", "100", "950"),
        ("O2-001", "US-01", "O2", "001", "B-01", None, "2026-11-10", "1", "USD", "200", "0", "0", None),
    ],
    "fees": [
        (f"{order}-{fee}", "US-01", order, "001", fee, amount, currency, "订单行", "合成样例 A")
        for order, fee, amount, currency in [
            ("O1", "cost", "1400", "CNY"), ("O1", "platform_fee", "120", "USD"),
            ("O1", "fulfillment_fee", "80", "USD"), ("O1", "ad_fee", "150", "USD"),
            ("O2", "cost", "80", "USD"), ("O2", "platform_fee", "20", "USD"),
            ("O2", "fulfillment_fee", "10", "USD"), ("O2", "ad_fee", "10", "USD"),
        ]
    ],
    "rates": [("FX1", "US-01", "2026-11-10", "USD/CNY", "7", "DEMO-FX", "FX1")],
    "expected": [
        ("P1", "US-01", "O1", "结算", "USD", "2026-11", "L1", "R1", "合成样例 A", "400"),
        ("P2", "US-01", "O1", "结算", "USD", "2026-11", "L2", "R1", "合成样例 A", "350"),
        ("P3", "US-01", "O1", "退款", "USD", "2026-11", "L3", None, None, "-100"),
        ("P4", "US-01", "O2", "结算", "USD", "2026-11", "L4", "R1", "合成样例 A", "170"),
    ],
    "actual": [
        ("S1", "US-01", "O1", "结算", "USD", "2026-11", "L1", "R1", "合成样例 A", "400", "收", "2026-11", "2026-11"),
        ("S2", "US-01", "O1", "结算", "USD", "2026-11", "L2", "R1", "合成样例 A", "350", "收", "2026-11", "2026-11"),
        ("S3", "US-01", "O1", "退款", "USD", "2026-11", "L3", None, None, "90", "扣", "2026-11", "2026-11"),
        ("S4", "US-01", "O2", "结算", "USD", "2026-11", "L4", "R1", "合成样例 A", "170", "收", "2026-11", "2026-11"),
    ],
}


def _csv(kind: str, rows) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(FIELDS[kind])
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def template_csv(kind: str) -> bytes:
    if kind not in FIELDS:
        raise FileError("未知模板对象。")
    return _csv(kind, [FIELDS[kind].values()])


def sample_file(kind: str, fmt: str) -> bytes:
    if kind not in FIELDS:
        raise FileError("未知样例对象。")
    rows = _ROWS[kind]
    if fmt == "csv":
        return _csv(kind, rows)
    if fmt == "json":
        records = [dict(zip(FIELDS[kind], row, strict=True)) for row in rows]
        return json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8")
    if fmt == "xlsx":
        wb = Workbook()
        ws = wb.active
        ws.title = kind
        ws.append(list(FIELDS[kind]))
        for row in rows:
            ws.append(row)
        stream = io.BytesIO()
        wb.save(stream)
        return stream.getvalue()
    raise FileError("仅支持 csv、json、xlsx 格式。")


def main() -> None:
    parser = argparse.ArgumentParser(description="导出 DEMO / US-01 合成样例 A 和空白模板")
    parser.add_argument("directory", type=Path, help="新建输出目录")
    folder = parser.parse_args().directory
    folder.mkdir(parents=True, exist_ok=False)
    for kind in FIELDS:
        (folder / f"template-{kind}.csv").write_bytes(template_csv(kind))
        for fmt in ("csv", "json", "xlsx"):
            (folder / f"DEMO-US-01-A-{kind}.{fmt}").write_bytes(sample_file(kind, fmt))


if __name__ == "__main__":
    main()
