# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在 OOXML 副本中只改目标工作表。保留其他工作簿部件、图形、公式和样式引用。"""

from __future__ import annotations

import re
from collections import defaultdict
from zipfile import ZipFile

from lxml import etree
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries

from drawing.xlsx_xml import TAG, parse, protection, sheet_paths


def _update_range(node, column, *, row=None):
    if node is None or not node.get("ref"):
        return
    c1, r1, c2, r2 = range_boundaries(node.get("ref"))
    if None in (c1, r1, c2, r2) or row is not None and (row != r1 or c2 + 1 != column):
        return
    node.set("ref", f"{get_column_letter(c1)}{r1}:{get_column_letter(max(c2, column))}{r2}")


def _column_width(root, sheet_data, column):
    cols = root.find(TAG + "cols")
    if cols is None:
        cols = etree.Element(TAG + "cols")
        root.insert(root.index(sheet_data), cols)
    for col in cols:
        if int(col.get("min")) <= column <= int(col.get("max")):
            return
    desc = etree.Element(TAG + "col", min=str(column), max=str(column), width="26", customWidth="1")
    cols.insert(sum(int(c.get("min")) < column for c in cols), desc)


def _cell(row, number, column):
    existing = row.findall(TAG + "c")
    style = None
    before = len(existing)
    for i, cell in enumerate(existing):
        addr = cell.get("r")
        if not addr:
            raise ValueError("工作表缺少单元格地址。")
        _, pos = coordinate_to_tuple(addr)
        if pos == column:
            return cell
        if pos > column:
            before = i
            break
        if cell.get("s") is not None:
            style = cell.get("s")
    new = etree.Element(TAG + "c", r=f"{get_column_letter(column)}{number}")
    if style is not None:
        new.set("s", style)
    row.insert(before, new)
    return new


def _patch(xml, header, changes):
    root = parse(xml)
    guard = protection(root)
    if guard.locked:
        raise ValueError("工作表已受保护。")
    blocked = guard.blocked_rows(header.name_column, max(r for r, _ in changes))
    sheet_data = root.find(TAG + "sheetData")
    if sheet_data is None:
        raise ValueError("工作表缺少行数据。")
    if header.append:
        _column_width(root, sheet_data, header.name_column)
        _update_range(root.find(TAG + "dimension"), header.name_column)
        _update_range(root.find(TAG + "autoFilter"), header.name_column, row=header.row)
    edits = defaultdict(dict)
    for (r, c), value in changes.items():
        edits[r][c] = value
    for row in sheet_data.iterchildren(TAG + "row"):
        number = int(row.get("r", "0"))
        if number not in edits:
            continue
        if number in blocked:
            raise ValueError(f"第 {number} 行目标属于合并格或数组公式，请手工处理。")
        for col, value in edits.pop(number).items():
            cell = _cell(row, number, col)
            if cell.find(TAG + "f") is not None:
                raise ValueError(f"第 {number} 行名称列含公式。")
            if cell.get("cm") or cell.get("vm"):
                raise ValueError(f"第 {number} 行含动态单元格，已停止保存。")
            for tag in ("v", "is"):
                old = cell.find(TAG + tag)
                if old is not None:
                    cell.remove(old)
            cell.set("t", "inlineStr")
            inline = etree.Element(TAG + "is")
            cell.insert(0, inline)
            etree.SubElement(inline, TAG + "t").text = value
            if spans := row.get("spans"):
                match = re.fullmatch(r"(\d+):(\d+)", spans)
                if match:
                    row.set("spans", f"{match[1]}:{max(int(match[2]), col)}")
    if edits:
        raise ValueError("工作表缺少目标行，已停止写入。")
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


def patch_workbook(original, temp, headers, updates):
    with ZipFile(original) as source, ZipFile(temp, "w") as target:
        mapping = sheet_paths(source)
        patches = {mapping[title]: title for title in updates}
        target.comment = source.comment
        for entry in source.infolist():
            payload = source.read(entry)
            if entry.filename in patches:
                sheet = patches[entry.filename]
                payload = _patch(payload, headers[sheet], updates[sheet])
            target.writestr(entry, payload)
