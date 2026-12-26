"""只导出已授权、已筛选记录的标准字段和来源，不导出未映射的原始列。"""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable

from imports.files import FIELDS

_METADATA = (
    "id", "batch_id", "version", "source", "kind", "period", "record_id", "line", "file_id",
    "template_version", "observed_at", "actor", "time", "status", "reason", "previous_id", "manual_id", "linked_id",
    "candidate_source", "candidate_record_id", "decided_by", "decided_at",
)
_VALUES = tuple(dict.fromkeys(
    field for fields in FIELDS.values() for field in fields if field not in _METADATA
))


def _cell(value: object) -> str:
    if value is None:
        return ""
    text = str(value)
    # 保留带符号金额；运算式与可隐藏在空白、BOM 之后的公式一律按文本输出。
    if re.fullmatch(r"-[0-9]+(?:\.[0-9]+)?", text):
        return text
    if re.match(r"[\s\ufeff\u200b]*[=+@＝＋－＠-]", text) or text.startswith(("\t", "\n", "\r")):
        return "'" + text
    return text


def records_csv(items: Iterable[dict]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
    writer.writerow(_METADATA + _VALUES)
    for item in items:
        writer.writerow([_cell(item.get(key)) for key in _METADATA] +
                        [_cell(item["values"].get(key)) for key in _VALUES])
    return stream.getvalue().encode("utf-8-sig")
