# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""复核工作簿与本机补名交换表。外部输入只允许改变已经登记的名称候选。"""

from __future__ import annotations

import math
import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from drawing.files import publish_copy
from drawing.tabular import read_sheets

from .patches import apply_to_entity
from .plan import LABEL, safe_name


def sheet(book, title, headline, subtitle, headers, widths, rows, editable=()):
    ws = book.create_sheet(title)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:4"
    ws.sheet_properties.tabColor = "08796F"
    ws.freeze_panes = "D5"
    ws.row_dimensions[1].height = 35
    ws.row_dimensions[2].height = 32
    ws.row_dimensions[3].height = 9
    ws.row_dimensions[4].height = 28

    def cell(r, c, v, base, color, bold=False, size=10, align="left"):
        target = ws.cell(r, c)
        if isinstance(v, str):
            target.value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", " ", v.replace(r"\P", "\n"))[
                :30000
            ]
            target.data_type = "s"
        else:
            target.value = v
        target.font = Font(name="微软雅黑", size=size, color=color, bold=bold)
        target.fill = PatternFill("solid", fgColor=base)
        target.alignment = Alignment(
            horizontal=align, vertical="center", wrap_text=True, indent=1 if align == "left" else 0
        )
        target.border = Border(bottom=Side(style="hair", color="C9E3DC"))
        return target

    for r, value in enumerate((headline, subtitle), 1):
        ws.merge_cells(start_row=r, end_row=r, start_column=1, end_column=len(headers))
        cell(
            r,
            1,
            value,
            "143B38" if r == 1 else "E5F6EF",
            "FFFFFF" if r == 1 else "155A52",
            r == 1,
            16 if r == 1 else 10,
        )
    for c, (name, width) in enumerate(zip(headers, widths), 1):
        ws.column_dimensions[get_column_letter(c)].width = width
        cell(4, c, name, "08796F" if c in editable else "1F4D4A", "FFFFFF", True, 10, "center")
    for r, row in enumerate(rows, 5):
        lines = 1
        for c, value in enumerate(row, 1):
            field = cell(
                r,
                c,
                value,
                "E5F1FC" if c in editable else "FFFFFF" if r % 2 else "F1F8F6",
                "155C9E" if c in editable else "173330",
                c in editable,
            )
            if isinstance(value, str):
                lines = max(
                    lines,
                    sum(
                        max(1, math.ceil(len(part) * 1.75 / (widths[c - 1] - 2)))
                        for part in field.value.splitlines()
                    ),
                )
        ws.row_dimensions[r].height = min(280, 10 + 17 * lines)
    ws.auto_filter.ref = f"A4:{get_column_letter(len(headers))}{max(4, ws.max_row)}"
    return ws


def _workbook():
    book = Workbook()
    book.remove(book.active)
    book.properties.creator = "图纸出表"
    return book


HEADERS = (
    "定位ID",
    "关联对象",
    "部件名称",
    "编号",
    "长(mm)",
    "宽(mm)",
    "厚(mm)",
    "数量",
    "图层",
    "原始行",
    "备注/工艺",
    "已有候选",
    "类型",
    "图纸指纹",
)


def names_book(plan, path):
    if not plan.names():
        raise ValueError("本次没有缺名候选。")

    def write(dest):
        book = _workbook()
        rows = []
        for edit in plan.names():
            item = edit.item
            rows.append(
                [
                    edit.key,
                    edit.target.handle,
                    "",
                    item.code,
                    *item.sizes,
                    item.quantity,
                    item.layer,
                    edit.original,
                    item.notes,
                    edit.proposal,
                    edit.kind,
                    plan.source.digest,
                ]
            )
        ws = sheet(
            book,
            "名称候选",
            f"校订名称候选    /    {len(rows)} 行",
            "仅填写 C 列，可用主程序的智能补名。保留定位 ID、图纸指纹和原始列。导回后仍需勾选。",
            HEADERS,
            (26, 15, 24, 16, 14, 14, 12, 10, 23, 55, 32, 24, 14, 73),
            rows,
            (3,),
        )
        ws.column_dimensions["N"].hidden = True
        book.save(dest)
        book.close()

    return publish_copy(Path(path), write)


def load_names(plan, path):
    source = next((ws for ws in read_sheets(Path(path)) if ws.title == "名称候选"), None)
    if not source or len(source.rows) < 4 or tuple(source.rows[3]) != HEADERS:
        raise ValueError("请导入本次导出的名称候选 XLSX 副本，表头与列顺序必须相同。")
    expected = {edit.key: edit for edit in plan.names()}
    changes = {}
    seen = set()
    for i, row in enumerate(source.rows[4:], 4):
        if not any(row):
            continue
        key = source.cell(i, 0)
        if key not in expected or key in seen or source.cell(i, 13) != plan.source.digest:
            raise ValueError(f"第 {i + 1} 行定位 ID 重复、失效或不属于本图。")
        seen.add(key)
        if source.cell(i, 1) != expected[key].target.handle or source.cell(i, 12) != expected[key].kind:
            raise ValueError(f"第 {i + 1} 行的对象不匹配。")
        if (i, 2) in source.formulas:
            raise ValueError(f"第 {i + 1} 行是公式，请填写实际名称。")
        if v := source.cell(i, 2).strip():
            changes[key] = safe_name(v)
    if not changes:
        raise ValueError("没有找到填写后的名称。")
    return changes


def audit_book(plan, compiled, path, out_digest):
    book = _workbook()
    groups = {}
    for edit in plan.edits:
        if edit.key in compiled.chosen and edit.kind != LABEL:
            groups.setdefault(edit.target.handle, []).append((edit, compiled.chosen[edit.key]))
    rows = []
    for edit in plan.edits:
        if edit.key not in compiled.chosen:
            continue
        target = edit.target
        value = compiled.chosen[edit.key]
        new = apply_to_entity(groups[target.handle]) if edit.kind != LABEL else value
        rows.append(
            (
                edit.kind,
                target.handle,
                compiled.labels.get(edit.key, ""),
                target.layer,
                edit.location,
                edit.original,
                new,
                value,
                edit.reason,
            )
        )
    sheet(
        book,
        "校订清单",
        f"校订清单    /    {len(rows)} 项 · {len(compiled.expected)} 个原有文字 · {len(compiled.labels)} 个新增文字",
        "原文件未改动。坐标为图纸原始坐标，图层和对象句柄可用于定位。请在 CAD 中打开副本确认字体、换行和遮挡。",
        ("类型", "原句柄", "新增句柄", "图层", "定位 XY", "原始内容", "校订后", "采用值", "建议依据"),
        (14, 14, 14, 22, 30, 56, 56, 22, 43),
        rows,
        (7,),
    )
    checks = [
        ("原图", plan.source.path.name),
        ("原文件 SHA256", plan.source.digest),
        ("副本 SHA256", out_digest),
        ("图纸版本", plan.source.version),
        ("新增不打印图层", compiled.label_layer or "无"),
        ("未编辑字节", "逐段一致"),
        ("结构回读", "通过"),
        ("对象复查", "编号、尺寸、件数及排列顺序保持不变"),
    ]
    checks.extend((k, v) for k, v in plan.source.skipped.items())
    sheet(
        book,
        "核验记录",
        "原件与副本核查",
        "保留既有图纸中的历史问题。只核验本次编辑范围，不证明整张图纸正确。",
        ("检查项", "结果"),
        (36, 82),
        checks,
    )
    book["核验记录"].freeze_panes = "B5"
    book.save(path)
    book.close()
