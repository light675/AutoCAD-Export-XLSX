# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""受限读取普通 XLSX 的工作表清单、合并格和公式范围。保留原有命名空间。"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, field
from zipfile import ZipFile

from lxml import etree
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
TAG = "{" + MAIN + "}"


def parse(xml: bytes):
    if len(xml) > 96 * 1024 * 1024:
        raise ValueError("单个 XML 超过 96 MB，请拆分工作表。")
    parser = etree.XMLParser(load_dtd=False, no_network=True, resolve_entities=False, huge_tree=False)
    try:
        root = etree.fromstring(xml, parser)
        if root.getroottree().docinfo.doctype:
            raise ValueError("工作簿包含不受支持的 DTD。")
        return root
    except etree.XMLSyntaxError as exc:
        raise ValueError("工作簿的 XML 内容异常，无法安全编辑。") from exc


def sheet_paths(book: ZipFile) -> dict[str, str]:
    rels = parse(book.read("xl/_rels/workbook.xml.rels"))
    available = {}
    for ref in rels:
        if ref.get("TargetMode") == "External" or not ref.get("Type", "").endswith("/worksheet"):
            continue
        target = ref.get("Target", "")
        path = posixpath.normpath(posixpath.join("xl", target)).lstrip("/")
        if not path.startswith("xl/worksheets/") or path not in book.namelist():
            raise ValueError("工作表引用无效，不能定位工作表。")
        available[ref.get("Id")] = path
    root = parse(book.read("xl/workbook.xml"))
    result = {}
    for node in root.iter(TAG + "sheet"):
        rid = node.get(RID)
        if rid in available:
            result[node.get("name")] = available[rid]
    if not result:
        raise ValueError("无法定位工作表，请另存为普通 XLSX。")
    return result


@dataclass
class Protection:
    locked: bool = False
    areas: list[tuple[int, int, int, int]] = field(default_factory=list)

    def blocked(self, row: int, column: int):
        return self.locked or any(c1 <= column <= c2 and r1 <= row <= r2 for c1, r1, c2, r2 in self.areas)

    def blocked_rows(self, column: int, last: int) -> set[int]:
        """为目标列合并区间，避免在成千个合并格中逐行反复查询。"""
        spans = sorted((r1, min(r2, last)) for c1, r1, c2, r2 in self.areas if c1 <= column <= c2)
        covered = set()
        previous = 0
        for first, end in spans:
            if end > previous:
                covered.update(range(max(previous + 1, first), end + 1))
                previous = end
        return covered


def protection(root) -> Protection:
    protected = root.find(TAG + "sheetProtection")
    locked = protected is not None and protected.get("sheet", "1").casefold() not in ("0", "false")
    result = Protection(locked)
    # 数组公式和动态区域内的非锚点格看起来可能为空。
    for element in root.iter(TAG + "mergeCell", TAG + "f"):
        ref = element.get("ref")
        if ref:
            coords = range_boundaries(ref)
            if None in coords:
                raise ValueError("工作表有无法解析的合并或数组公式范围。")
            result.areas.append(coords)
    return result


def protections(path, titles) -> dict[str, Protection]:
    with ZipFile(path) as archive:
        paths = sheet_paths(archive)
        return {title: protection(parse(archive.read(paths[title]))) for title in titles if title in paths}


def ensure_cell(row, number, column):
    """查找目标格。空格在原行内按列序补上，继承左侧样式，不改变其他列顺序。"""
    existing = row.findall(TAG + "c")
    style = None
    before = len(existing)
    for i, cell in enumerate(existing):
        addr = cell.get("r")
        if not addr:
            raise ValueError("工作表缺少单元格地址。")
        row_no, pos = coordinate_to_tuple(addr)
        if row_no != number:
            raise ValueError("单元格地址与行号不符。")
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
