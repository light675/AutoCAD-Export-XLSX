# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""有界读取 CSV 和 XLSX。保留原行列位置、公式标记、工作表名和 CSV 的编码信息。"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zipfile import BadZipFile, ZipFile

MAX_BYTES = 100 * 1024 * 1024
MAX_XML = 256 * 1024 * 1024
MAX_COLS = 512
MAX_ROWS = 120000
MAX_CELLS = 2500000


def string(value):
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat().split("T")[0]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("表格包含无穷数值。")
        if value.is_integer():
            return str(int(value))
    return str(value)


@dataclass
class Sheet:
    title: str
    rows: list[list[str]]
    formulas: set[tuple[int, int]] = field(default_factory=set)
    hidden: bool = False
    separator: str = ","
    encoding: str = "utf-8-sig"
    newline: str = "\r\n"
    preamble: str = ""
    numbers: set[tuple[int, int]] = field(default_factory=set, repr=False)

    def cell(self, row: int, column: int) -> str:
        if not (0 <= row < len(self.rows) and 0 <= column < len(self.rows[row])):
            return ""
        return self.rows[row][column]

    @property
    def width(self):
        return max((len(row) for row in self.rows), default=0)


def _check_size(path):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("表格超过 100 MB，请分表后导入。")


def _decode(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    try:
        return data.decode("utf-8"), "utf-8-sig"
    except UnicodeDecodeError:
        try:
            return data.decode("gb18030"), "gb18030"
        except UnicodeDecodeError as exc:
            raise ValueError("无法识别表格编码，请使用 UTF-8、UTF-16 或 GB18030。") from exc


def csv_sheet(path: Path) -> Sheet:
    _check_size(path)
    text, encoding = _decode(path.read_bytes())
    if "\0" in text:
        raise ValueError("文件含二进制内容，请另存为 CSV。")
    newline = "\r\n" if "\r\n" in text else "\n"
    match = re.match(r"^sep=([,;\t])\r?\n", text, flags=re.IGNORECASE)
    if match:
        sep, preamble = match[1], match[0]
        text = text[match.end() :]
    else:
        preamble = ""
        sample = text[:16384]
        try:
            sep = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
        except csv.Error:
            header = max(sample.splitlines()[:30], key=lambda s: sum(s.count(c) for c in ",;\t"), default="")
            sep = max(",;\t", key=header.count)
    data = []
    cells = 0
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True)
        for row in reader:
            cells += len(row)
            if len(row) > MAX_COLS or len(data) >= MAX_ROWS or cells > MAX_CELLS:
                raise ValueError("CSV 行列过多，请按柜组分表导入。")
            data.append(row)
    except csv.Error as exc:
        raise ValueError(f"第 {reader.line_num} 行 CSV 引号、字段大小或分隔符异常。") from exc
    if not data:
        raise ValueError("表格没有数据。")
    return Sheet("CSV", data, separator=sep, encoding=encoding, newline=newline, preamble=preamble)


def check_zip(path: Path):
    _check_size(path)
    try:
        with ZipFile(path) as book:
            files = book.infolist()
            if len(files) > 8000 or sum(i.file_size for i in files) > MAX_XML:
                raise ValueError("工作簿展开后过大，请拆分为较小的 XLSX。")
            names = {i.filename for i in files}
            if len(names) != len(files) or any(info.flag_bits & 1 for info in files):
                raise ValueError("工作簿含重复资源或受密码保护。")
            if not {"xl/workbook.xml", "[Content_Types].xml"}.issubset(names):
                raise ValueError("缺少工作簿结构。")
            if any("vbaproject" in n.casefold() or n.startswith("_xmlsignatures/") for n in names):
                raise ValueError("不处理含宏或数字签名的工作簿，请另存为普通 XLSX。")
    except BadZipFile as exc:
        raise ValueError("无法读取 XLSX，请检查格式或密码保护。") from exc


def xlsx_sheets(path: Path, *, titles: set[str] | None = None, track_numbers=False) -> list[Sheet]:
    """以只读方式取值，绝不执行公式。公式单元格独立标记，以便保留或要求核对。"""
    from openpyxl import load_workbook

    check_zip(path)
    sheets = []
    cells = 0
    try:
        book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.worksheets) > 100:
                raise ValueError("工作簿超过 100 张工作表，请拆分后导入。")
            for ws in book.worksheets:
                if titles is not None and ws.title not in titles:
                    continue
                sheet = Sheet(ws.title, [], hidden=ws.sheet_state != "visible")
                # 不信任 XML 标注的 used range，避免因样式延伸到最后一列而耗尽内存。
                ws.reset_dimensions()
                for r, row in enumerate(ws.rows):
                    cells += len(row)
                    if r >= MAX_ROWS or len(row) > MAX_COLS or cells > MAX_CELLS:
                        raise ValueError(f"工作表「{ws.title}」行列过多，请拆分或删除多余格式。")
                    values = []
                    for c, cell in enumerate(row):
                        if cell.data_type == "f":
                            sheet.formulas.add((r, c))
                            if not isinstance(cell.value, str):
                                # 数组公式和模拟运算表为对象。比较结构与表达式，避免比较进程内地址。
                                formula = cell.value
                                values.append(
                                    repr((sorted(dict(formula).items()), getattr(formula, "text", None)))
                                )
                                continue
                        if track_numbers and cell.data_type == "n" and isinstance(cell.value, (int, float)):
                            sheet.numbers.add((r, c))
                        if cell.data_type == "n" and isinstance(cell.value, int) and cell.value >= 0:
                            # 编号可能按 0000 显示。仅对纯零掩码还原前导零，不解释任意 Excel 格式。
                            mask = cell.number_format or ""
                            if re.fullmatch("0{2,32}", mask):
                                values.append(str(cell.value).zfill(len(mask)))
                                continue
                        values.append(string(cell.value))
                    while values and not values[-1]:
                        values.pop()
                    sheet.rows.append(values)
                sheets.append(sheet)
        finally:
            book.close()
    except (KeyError, TypeError, ArithmeticError, BadZipFile) as exc:
        raise ValueError("工作簿结构异常，请用 Excel 另存为标准 XLSX 后再导入。") from exc
    return sheets


def read_sheets(path: Path) -> list[Sheet]:
    if path.suffix.casefold() == ".csv":
        return [csv_sheet(path)]
    if path.suffix.casefold() == ".xlsx":
        return xlsx_sheets(path)
    raise ValueError("支持 UTF-8、GB18030 或 UTF-16 CSV，以及普通 XLSX。")
