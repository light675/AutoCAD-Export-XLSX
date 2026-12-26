# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把核价输入写入新的内部副本。保留模板和嵌入图形，清除旧的 Excel 公式缓存。"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from lxml import etree

from drawing.files import publish_copy
from drawing.quote_template import PRINT
from drawing.xlsx_xml import TAG, ensure_cell, parse, protection, sheet_paths

from .pricing import Pricing
from .reader import verify_snapshot


def _xml(root):
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


def _rewrite(cell, value, *, allow_rate_override):
    if value.formula or cell.get("cm") or cell.get("vm"):
        raise ValueError("不允许写入公式或修改动态单元格。")
    if cell.find(TAG + "f") is not None and not allow_rate_override:
        raise ValueError("只能在明确改填行价时替换模板的分类链接。")
    for tag in ("v", "is", "f"):
        for old in cell.findall(TAG + tag):
            cell.remove(old)
    if value.number or not value.text:
        cell.set("t", "n")
        if value.text:
            child = etree.Element(TAG + "v")
            child.text = value.text
            cell.insert(0, child)
    else:
        cell.set("t", "inlineStr")
        inline = etree.Element(TAG + "is")
        cell.insert(0, inline)
        etree.SubElement(inline, TAG + "t").text = value.text


def _patch_sheet(payload, title, changes, editor):
    if not changes and b"</v>" not in payload and b":v>" not in payload:
        return payload
    root = parse(payload)
    changed = False
    if changes:
        guard = protection(root)
        if guard.locked:
            raise ValueError(f"「{title}」工作表受保护，已停止写入。")
        # 费用名称通常合并 A:B，仅允许编辑其左上角。数组公式一律拒绝覆盖。
        by_row = defaultdict(dict)
        for (r, c), value in changes.items():
            by_row[r + 1][c + 1] = value
        for row in root.iter(TAG + "row"):
            no = int(row.get("r", "0"))
            if no not in by_row:
                continue
            for col, value in by_row.pop(no).items():
                if guard.blocked(no, col):
                    fee_name = title == PRINT and no - 1 in editor.data.fees and col == 1
                    if not fee_name or root.find(f".//{TAG}mergeCell[@ref='A{no}:B{no}']") is None:
                        raise ValueError(f"「{title}」第 {no} 行目标属于合并格或数组公式。")
                cell = ensure_cell(row, no, col)
                replace_link = title == PRINT and col == 10 and no - 1 in editor.links and value.number
                _rewrite(cell, value, allow_rate_override=replace_link)
                changed = True
        if by_row:
            raise ValueError(f"「{title}」缺少待更新的行。")
    for formula in root.iter(TAG + "f"):
        cell = formula.getparent()
        if cell.tag != TAG + "c":
            continue
        cached = cell.find(TAG + "v")
        if cached is not None and cached.text is not None:
            cell.remove(cached)
            cell.set("t", "n")
            changed = True
    return _xml(root) if changed else payload


def _book_xml(payload):
    root = parse(payload)
    guard = root.find(TAG + "workbookProtection")
    if guard is not None and guard.get("lockStructure", "0").lower() in ("1", "true"):
        raise ValueError("工作簿结构受保护，已停止写入。")
    calc = root.find(TAG + "calcPr")
    if calc is None:
        calc = etree.Element(TAG + "calcPr")
        following = {
            "oleSize",
            "customWorkbookViews",
            "pivotCaches",
            "smartTagPr",
            "smartTagTypes",
            "webPublishing",
            "fileRecoveryPr",
            "webPublishObjects",
            "extLst",
        }
        pos = next((i for i, c in enumerate(root) if c.tag in {TAG + t for t in following}), len(root))
        root.insert(pos, calc)
    calc.attrib.update({"calcMode": "auto", "fullCalcOnLoad": "1", "forceFullCalc": "1"})
    return _xml(root)


def _relations(name, payload):
    root = parse(payload)
    changed = False
    for rel in list(root):
        if rel.get("TargetMode", "").casefold() == "external":
            raise ValueError("内部工作簿包含外部链接。请使用工作台重新导出的报价表。")
        if (name == "xl/_rels/workbook.xml.rels" and rel.get("Type", "").endswith("/calcChain")) or (
            name == "[Content_Types].xml" and rel.get("PartName") == "/xl/calcChain.xml"
        ):
            root.remove(rel)
            changed = True
    return _xml(root) if changed else payload


def _write(temp, editor):
    edits = defaultdict(dict)
    for (title, r, c), value in editor.edits.items():
        edits[title][r, c] = value
    with ZipFile(editor.data.path) as source, ZipFile(temp, "w") as target:
        names = sheet_paths(source)
        sheets = {name: title for title, name in names.items()}
        if len(names) != len(sheets) or not set(edits).issubset(names):
            raise ValueError("工作表映射不完整。")
        target.comment = source.comment
        for entry in source.infolist():
            name = entry.filename
            if name == "xl/calcChain.xml":
                continue
            payload = source.read(entry)
            if name in sheets:
                title = sheets[name]
                payload = _patch_sheet(payload, title, edits.get(title, {}), editor)
            elif name == "xl/workbook.xml":
                payload = _book_xml(payload)
            elif name == "[Content_Types].xml" or name.endswith(".rels"):
                payload = _relations(name, payload)
            target.writestr(entry, payload)


def save_pricing(editor: Pricing, target: Path) -> Path:
    """价格未填完时也可留存内部进度，客户版本仍须另行通过全部校验。"""
    target = Path(target)
    if target.suffix.casefold() != ".xlsx":
        raise ValueError("内部核价副本必须保存为 XLSX 文件。")
    if not editor.edits:
        raise ValueError("尚未修改核价内容。")

    def writer(temp):
        verify_snapshot(editor.data)
        _write(temp, editor)
        saved = Pricing.open(temp)
        if saved.calc != editor.calc or saved.usage != editor.usage:
            raise ValueError("核价后副本回读的状态或金额与预览不符。")
        for key, expected in editor.edits.items():
            actual = saved.read(*key)
            if actual.number and expected.number and Decimal(expected.text) == Decimal(actual.text):
                continue
            if expected != actual:
                raise ValueError(f"「{key[0]}」第 {key[1] + 1} 行回读校验未通过。")
        verify_snapshot(editor.data)

    return publish_copy(target, writer)
