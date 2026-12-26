# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把用户明确选定的建议另存为副本。原值、公式、合并范围和源文件指纹均参与复查。"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from drawing.files import publish_copy
from drawing.tabular import read_sheets

from .source import Source
from .types import checked_name, needs_name


def write_names(source: Source, changes: dict[str, str], target: Path | None = None) -> Path:
    """changes 只接受界面或 API 预览返回的记录 ID 与批准的名称。"""
    if not changes:
        raise ValueError("请至少确认一条要补充的名称。")
    source.check_current()
    index = {item.key: item for item in source.rows}
    updates = defaultdict(dict)
    for key, name in changes.items():
        item = index.get(key)
        if item is None or not item.missing:
            raise ValueError("所选行不存在，或原表已有名称。")
        safe = checked_name(name)
        for sheet, row, col in ((item.sheet, item.row, item.name_column), *item.linked):
            header = source.headers[sheet]
            if (
                col != header.name_column
                or row < header.data
                or updates[sheet].setdefault((row, col), safe) != safe
            ):
                raise ValueError("修改位置发生冲突，请重新读取表格。")
    sheets = {sheet.title: sheet for sheet in read_sheets(source.path)}
    for title, edits in updates.items():
        original = sheets[title]
        for r, c in edits:
            if (
                (r - 1, c - 1) in original.formulas
                or not needs_name(original.cell(r - 1, c - 1))
                or r > len(original.rows)
            ):
                raise ValueError("目标已含名称或公式，已停止保存。")
        head = source.headers[title]
        if head.append:
            if head.name_column <= original.width:
                raise ValueError("名称列定位异常，请重新读取。")
            edits[(head.row, head.name_column)] = "部件名称"
    output = target or source.path.with_name(source.path.stem + "_已补名称" + source.path.suffix)
    if output.suffix.casefold() != source.path.suffix.casefold():
        raise ValueError("补名副本需与原表保持相同格式。")

    def writer(temp):
        source.check_current()
        if source.path.suffix.casefold() == ".csv":
            sheet = sheets["CSV"]
            _patch_csv(source.path, temp, sheet, source.headers["CSV"], updates["CSV"])
        else:
            from .xlsx import patch_workbook

            patch_workbook(source.path, temp, source.headers, updates)
        source.check_current()
        _verify(sheets, temp, updates)

    return publish_copy(output, writer)


def _verify(sheets, output, updates):
    """保存前回读，逐单元格验证除明确编辑外的原值、公式文本和工作表结构。"""
    saved = read_sheets(output)
    if [s.title for s in saved] != list(sheets):
        raise ValueError("副本工作表顺序发生变化，已停止保存。")
    for sheet in saved:
        old = sheets[sheet.title]
        changes = updates.get(sheet.title, {})
        if old.formulas != sheet.formulas or len(old.rows) != len(sheet.rows):
            raise ValueError("副本行数或公式发生变化，已停止保存。")
        for r, values in enumerate(old.rows, 1):
            for c, value in enumerate(values, 1):
                if sheet.cell(r - 1, c - 1) != changes.get((r, c), value):
                    raise ValueError(f"回读核对未通过，位置为第 {r} 行第 {c} 列。")
        if any(sheet.cell(r - 1, c - 1) != value for (r, c), value in changes.items()):
            raise ValueError("未能在目标单元格读回全部新增名称。")


def _records(text, sep):
    """返回逻辑行中每个原始字段的字符区间，保留引号、BOM、换行和未修改的字节。"""
    start = pos = 0
    quoted = False
    fields = []
    while pos < len(text):
        c = text[pos]
        if quoted:
            if c == '"':
                if pos + 1 < len(text) and text[pos + 1] == '"':
                    pos += 2
                    continue
                quoted = False
        elif c == '"' and pos == start:
            quoted = True
        elif c == sep:
            fields.append((start, pos))
            start = pos + 1
        elif c in "\r\n":
            fields.append((start, pos))
            yield fields
            fields = []
            pos += int(text[pos : pos + 2] == "\r\n")
            start = pos + 1
        pos += 1
    if quoted:
        raise ValueError("CSV 存在未结束的引号。")
    if start < len(text) or fields:
        yield [*fields, (start, len(text))]


def _patch_csv(path, temp, sheet, head, edits):
    data = path.read_bytes()
    encoding = sheet.encoding
    if encoding == "utf-16":
        encoding = "utf-16-be" if data.startswith(b"\xfe\xff") else "utf-16-le"
    if encoding == "utf-8-sig":
        encoding = "utf-8"
    bom = next(
        (prefix for prefix in (b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff") if data.startswith(prefix)), b""
    )
    raw = data[len(bom) :].decode(encoding)
    body = raw[len(sheet.preamble) :]
    sep = sheet.separator
    changes = []
    col = head.name_column
    for row, fields in enumerate(_records(body, sep), 1):
        value = edits.get((row, col))
        if value is None and not (head.append and row >= head.data and sheet.rows[row - 1]):
            continue
        replacement = '"' + value.replace('"', '""') + '"' if value else ""
        if len(fields) < col:
            start = end = fields[-1][1]
            replacement = sep * (col - len(fields)) + replacement
        else:
            start, end = fields[col - 1]
        changes.append((start, end, replacement))
    pieces = [sheet.preamble]
    cursor = 0
    for start, end, replacement in changes:
        pieces.extend((body[cursor:start], replacement))
        cursor = end
    pieces.append(body[cursor:])
    temp.write_bytes(bom + "".join(pieces).encode(encoding))
