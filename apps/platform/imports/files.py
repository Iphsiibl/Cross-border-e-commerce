"""静态文件边界。只接受字节，不接受路径、网络地址或可执行对象。"""
from __future__ import annotations

import csv
import io
import json
import posixpath
import re
from dataclasses import dataclass
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from defusedxml.ElementTree import fromstring
from openpyxl.utils.cell import column_index_from_string


TEMPLATE_NOTE = "#字段说明：稳定的来源记录号"


_COMMON = {"record_id": TEMPLATE_NOTE, "shop": "店铺编号"}
_LINE = {**_COMMON, "order_no": "订单号", "line_no": "订单行号，保留前导零"}
_MATCH = {
    **_COMMON, "order_no": "订单号", "transaction_type": "交易类型",
    "currency": "币种", "period": "匹配账期 YYYY-MM", "detail_id": "双方共同明细号",
    "rate_version": "费率版本，未知留空", "basis": "费率依据，未知留空",
}
FIELDS = {
    "orders": {
        **_LINE, "sku": "店铺 SKU", "asin": "可选 ASIN", "transaction_date": "交易日 YYYY-MM-DD",
        "quantity": "数量", "currency": "币种", "sales": "整行标价销售（主单位）",
        "discount": "折扣（主单位）", "refund": "退款（主单位）", "received": "已收款（主单位，未知留空）",
    },
    "fees": {
        **_LINE, "fee_type": "费用类型 cost / platform_fee / fulfillment_fee / ad_fee",
        "amount": "金额（主单位）", "currency": "币种", "scope": "费用范围", "basis": "来源依据",
    },
    "rates": {
        **_COMMON, "rate_date": "适用日 YYYY-MM-DD", "direction": "币对与方向 USD/CNY（1 美元对应人民币数）",
        "rate": "十进制汇率", "rate_source": "汇率来源", "rate_version": "汇率版本",
    },
    "expected": {**_MATCH, "expected_amount": "带符号预期金额（主单位）"},
    "actual": {
        **_MATCH, "amount": "非负金额大小（主单位）", "sign_semantics": "收或扣",
        "original_period": "原交易周期", "settlement_period": "结算周期",
    },
}

class FileError(ValueError):
    """输入不合法，整份文件都不能进入预检。"""


@dataclass(frozen=True)
class SourceRow:
    line: int
    values: dict[str, str | None]


def _header(names: list[str | None]) -> list[str]:
    if not names or any(not s or not s.strip() for s in names):
        raise FileError("文件缺少表头或含空表头。")
    keys = [s.strip() for s in names if s is not None]
    if len(set(keys)) != len(keys):
        raise FileError("字段名重复。")
    return keys


def _table(rows) -> tuple[SourceRow, ...]:
    _, header = next(rows, (0, []))
    keys = _header(header)
    result = []
    for line, cells in rows:
        if len(cells) != len(keys):
            raise FileError(f"第 {line} 行列数与表头不一致。")
        result.append(SourceRow(line, dict(zip(keys, cells))))
    return tuple(result)


def _csv(text: str):
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(reader, [])
        yield 1, header
        while True:
            line = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                return
            if not row:
                continue
            if line == 2 and any(
                header == list(fields) and row == list(fields.values()) for fields in FIELDS.values()
            ):
                continue
            yield line, [s or None for s in row]
    except csv.Error as exc:
        raise FileError(f"CSV 第 {reader.line_num} 行结构错误。") from exc


def _record(pairs) -> dict:
    if not pairs:
        raise FileError("JSON 记录不能为空。")
    return dict(zip(_header([k for k, _ in pairs]), (v for _, v in pairs)))


def _invalid_number(_: str):
    raise FileError("JSON 含无效数值。")


def _json(text: str) -> tuple[SourceRow, ...]:
    try:
        data = json.loads(text, object_pairs_hook=_record, parse_float=str, parse_int=str,
                          parse_constant=_invalid_number)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise FileError("JSON 格式错误。") from exc
    if not isinstance(data, list):
        raise FileError("JSON 须为记录数组。")
    result = []
    for i, row in enumerate(data, 1):
        if not isinstance(row, dict) or any(v is not None and not isinstance(v, str)
                                            for v in row.values()):
            raise FileError(f"第 {i} 条记录应为仅含文本、数值或空值的对象。")
        result.append(SourceRow(i, {key: value or None for key, value in row.items()}))
    return tuple(result)


def _text(element) -> str | None:
    # si / is 仅直接文本和富文本片段属于值。rPh 内的注音不能拼入编号。
    if element is None:
        return None
    nodes = element.findall("{*}t") + element.findall("{*}r/{*}t")
    return "".join(node.text or "" for node in nodes) or None


def _sheet_rows(sheet, shared: list[str | None]):
    # 直接读取源 XML 的 v 文本，避免把 Excel 数值先转为 Python float。
    width = previous = 0
    for row in sheet.findall("{*}sheetData/{*}row"):
        line = int(row.get("r", previous + 1))
        if line <= previous:
            raise FileError("工作表行号重复或无效。")
        previous = line
        cells = []
        for cell in row.findall("{*}c"):
            column = len(cells) + 1
            if "r" in cell.attrib:
                match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]*)", cell.get("r"))
                if not match or int(match[2]) != line:
                    raise FileError(f"第 {line} 行单元格坐标无效。")
                column = column_index_from_string(match[1])
            if column <= len(cells) or column > 16384:
                raise FileError(f"第 {line} 行列号重复或无效。")
            kind = cell.get("t", "n")
            value = cell.findtext("{*}v") or None
            if kind == "s":
                if not value or not value.isdecimal() or int(value) >= len(shared):
                    raise FileError(f"第 {line} 行文本索引无效。")
                value = shared[int(value)]
            elif kind == "inlineStr":
                value = _text(cell.find("{*}is"))
            elif kind not in {"n", "str", "d"}:
                raise FileError(f"第 {line} 行含不支持的单元格。")
            cells.extend([None] * (column - len(cells) - 1))
            cells.append(value)
        if not width and (line != 1 or not cells):
            raise FileError("工作表首行缺少表头。")
        if not any(v is not None for v in cells):
            continue
        width = width or len(cells)
        yield line, cells + [None] * (width - len(cells))


def _xlsx(data: bytes, sheet: str | None) -> tuple[SourceRow, ...]:
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            if len(names) != len(archive.infolist()) or sum(
                item.file_size for item in archive.infolist()
            ) > 64 * 1024 * 1024:
                raise FileError("工作簿部件重复或解压体积超过 64 MiB。")

            def xml(name):
                return fromstring(archive.read(name), forbid_dtd=True)

            if any(name.lower().endswith(".bin") or name.startswith("xl/externalLinks/")
                   for name in names) or any(
                "macroenabled" in el.get("ContentType", "").lower() for el in xml("[Content_Types].xml")
            ):
                raise FileError("工作簿含宏或外部链接。")
            for path in names:
                if path.endswith(".rels") and any(
                    rel.get("TargetMode", "").lower() == "external" for rel in xml(path)
                ):
                    raise FileError("工作簿含外部链接。")
            sheets = xml("xl/workbook.xml").findall("{*}sheets/{*}sheet")
            if sheet is None and len(sheets) == 1:
                sheet = sheets[0].get("name")
            selected = [s for s in sheets if s.get("name") == sheet]
            if not sheet or len(selected) != 1:
                raise FileError("请指定工作簿中存在的唯一工作表。")
            rel_id = selected[0].attrib[
                "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            ]
            targets = [r.attrib["Target"] for r in xml("xl/_rels/workbook.xml.rels")
                       if r.get("Id") == rel_id and r.get("Type", "").endswith("/worksheet")]
            target, = targets
            path = posixpath.normpath(posixpath.join("xl", target)).lstrip("/")
            root = xml(path)
            if root.find(".//{*}f") is not None:
                raise FileError("工作表含公式，请先转换为静态值。")
            shared = []
            if "xl/sharedStrings.xml" in names:
                shared = [_text(si) for si in xml("xl/sharedStrings.xml").findall("{*}si")]
            return _table(_sheet_rows(root, shared))
    except FileError:
        raise
    except (BadZipFile, CompressionError, ParseError, KeyError, ValueError, RuntimeError,
            EOFError, OSError, LookupError) as exc:
        raise FileError("工作簿损坏或格式不受支持。") from exc


def read_rows(data: bytes, fmt: str, *, sheet: str | None = None) -> tuple[SourceRow, ...]:
    """CSV/XLSX 以物理行号定位，JSON 使用从 1 开始的记录序号。"""
    if fmt == "xlsx":
        return _xlsx(data, sheet)
    if fmt not in {"csv", "json"}:
        raise FileError("仅支持 csv、json、xlsx 格式。")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileError("请提供 UTF-8 编码的文件。") from exc
    return _table(_csv(text)) if fmt == "csv" else _json(text)
