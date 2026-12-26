# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在没有办公软件的电脑上回看核验表。只读本程序的固定明细页，不使用表内公式。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from drawing.dwg import _fingerprint
from drawing.tabular import MAX_BYTES, xlsx_sheets

from .inspection import ID

PAGES = {
    "逐项核对": "板号",
    "核验提示": "定位",
    "图面核对": "",
    "AI 复核": "板号",
    "板件定位": "板号",
    "DXF 算法": "部件编号",
    "DWG 实测": "部件编号",
    "实测索引": "板号",
    "DXF 三维": "板号",
    "DWG 三维": "板号",
}
FLAGS = {"状态", "结论", "AI 意见", "结论对照", "计价复核", "程序结果"}
ALERTS = {"差异", "异常", "需复核", "结论冲突", "待核", "试画", "提示", "冲突"}


@dataclass(frozen=True)
class Record:
    source_row: int
    code: str
    cells: tuple[str, ...]
    flagged: bool


@dataclass(frozen=True)
class Section:
    title: str
    heads: tuple[str, ...]
    entries: tuple[Record, ...]
    tip: str

    def select(self, keyword="", *, pending=False, code=""):
        key = " ".join(keyword.casefold().split())
        for entry in self.entries:
            if pending and not entry.flagged or code and code != entry.code:
                continue
            if key and key not in " ".join(" ".join(entry.cells).casefold().split()):
                continue
            yield entry


@dataclass(frozen=True)
class CheckBook:
    path: Path
    signature: bytes
    sections: dict[str, Section]
    warnings: dict[str, tuple[str, ...]]

    def verify(self):
        if (
            self.path.is_symlink()
            or not self.path.is_file()
            or self.path.stat().st_size > MAX_BYTES
            or _fingerprint(self.path) != self.signature
        ):
            raise ValueError("核验表已变化，请重新打开。")


def read_checks(path: Path, expected: str = "") -> CheckBook:
    """记录行号与同号关系，原板超限等提示可从其他工作表关联到对应板件。"""
    path = Path(path)
    if path.suffix.lower() != ".xlsx" or path.is_symlink() or not path.is_file():
        raise ValueError("请选择本软件生成的 03 交叉核验工作簿。")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("核验表超过 100 MB。")
    signature = _fingerprint(path)
    if expected and signature.hex() != expected:
        raise ValueError("核验表已被改动，无法关联本次成品。请复测图纸，或从更多菜单单独查看该表。")
    tables = {s.title: s for s in xlsx_sheets(path, titles=set(PAGES))}
    main = tables.get("逐项核对")
    if not main or main.rows[3:4] != [["板号", "结论", "差异项", "DXF 标注", "DWG 实测", "差值", "AI 意见"]]:
        raise ValueError("缺少本版的逐项核对页，请选择 03 交叉核验工作簿。")
    notes = {}
    if hints := tables.get("核验提示"):
        for i in range(4, len(hints.rows)):
            key = hints.cell(i, 1)
            if ID.fullmatch(key):
                notes.setdefault(key, []).append(hints.cell(i, 2))
    groups = {}
    flagged_codes = set(notes)
    for title, key in PAGES.items():
        if title not in tables:
            continue
        table = tables[title]
        if table.hidden or table.formulas or len(table.rows) < 4:
            raise ValueError(f"核验表「{title}」隐藏、含有公式或缺少表头。请使用原始工作簿。")
        headers = tuple(table.rows[3])
        if not 2 <= len(headers) <= 20 or (key and key not in headers):
            raise ValueError(f"核验表「{title}」的结构已变化。")
        flags = [j for j, name in enumerate(headers) if name in FLAGS]
        index = headers.index(key) if key else None
        rows = []
        for i in range(4, len(table.rows)):
            if not table.rows[i]:
                continue
            values = tuple(table.cell(i, j) for j in range(len(headers)))
            code = values[index] if index is not None and ID.fullmatch(values[index]) else ""
            attention = any(values[j] in ALERTS for j in flags)
            # 若图面有一处异常，计价会整批暂停。避免让「待核」淹没真正的差异板号。
            if code and any(values[j] in ALERTS and headers[j] != "计价复核" for j in flags):
                flagged_codes.add(code)
            rows.append(Record(i + 1, code, values, attention))
        groups[title] = Section(title, headers, tuple(rows), table.cell(1, 0))

    # 每页都能按同一批待核板号筛选，图面差异和未归号异常单独保留。
    sections = {
        name: Section(
            name,
            page.heads,
            tuple(
                Record(r.source_row, r.code, r.cells, r.flagged or r.code in flagged_codes)
                for r in page.entries
            ),
            page.tip,
        )
        for name, page in groups.items()
    }
    book = CheckBook(path, signature, sections, {k: tuple(v) for k, v in notes.items()})
    book.verify()
    return book
