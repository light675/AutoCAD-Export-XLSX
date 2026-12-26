# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可筛选的 CAD 目录对照。概览只汇总记录条数，逐行链接到来源及图元句柄。"""

from __future__ import annotations

from openpyxl import Workbook, load_workbook

import workbook_style as style

from .report import _record

PAIR = ("对照号", "状态", "类别", "编号", "变动项", "旧版内容", "新版内容", "配对说明")
WIDTHS = (11, 12, 17, 16, 17, 34, 34, 31)
SOURCE = (
    "对照号",
    "版本",
    "状态",
    "类别",
    "条次",
    "编号",
    "名称或标注",
    "图幅、规格与说明",
    "布局与图层",
    "文字句柄与坐标",
)
SIZES = (11, 9, 11, 17, 9, 14, 29, 35, 22, 23)


def _home(ws, data, starts):
    ws.title = "目录核对"
    ws.sheet_properties.tabColor = style.INK
    style.widths(ws, [23, 13, 13, 13, 13, 13, 13, 15])
    style.span(
        ws,
        1,
        1,
        8,
        "图纸出表    /    目录、材料与设备标注",
        bg=style.INK,
        color=style.PAPER,
        bold=True,
        size=16,
        indent=1,
    )
    ws.row_dimensions[1].height = 42
    count = len(data.changed)
    title = f"{count} 条差异或待配对记录" if count else "所列字段一致"
    style.span(
        ws,
        2,
        1,
        8,
        title + "    ·    仅对照清单文字，请另行核对图形和板件。",
        color=style.AMBER if count else style.TEAL,
        bg=style.WARN if count else style.MINT,
        size=12,
        bold=True,
        indent=1,
    )
    ws.row_dimensions[2].height = 33

    def bar(row, name, text):
        style.put(ws, row, 1, name, color=style.TEAL, bg=style.MINT, bold=True, align="center")
        style.span(ws, row, 2, 8, text, wrap=True, indent=1, bg=style.MIST)
        ws.row_dimensions[row].height = style.height_for(text, 80, minimum=30)

    for i, (name, doc) in enumerate([("旧版", data.before), ("新版", data.after)], 4):
        bar(i, name, f"{doc.path.name}    /    文件指纹前 16 位  {doc.digest[:16]}")
    labels = ("一致", "变更", "新增", "减少", "待配对")
    for c, text in enumerate(("清单类别", "旧版", "新版", *labels), 1):
        style.put(ws, 7, c, text, bg=style.TEAL, color=style.PAPER, bold=True, align="center")
    ws.row_dimensions[7].height = 30
    row = 8
    for name, sec in data.scope["sections"].items():
        values = (name, sec["before"], sec["after"], *(sec["counts"].get(k, 0) for k in labels))
        for i, value in enumerate(values, 1):
            alert = i >= 5 and value
            style.put(
                ws,
                row,
                i,
                value,
                bg=style.WARN if alert else style.MIST,
                color=style.AMBER if alert else style.TEXT,
                align="center",
                bold=bool(alert),
            )
        ws.row_dimensions[row].height = 28
        style.link(ws.cell(row, 1), "逐项对照", f"A{starts[name]}")
        row += 1
    row += 1
    for col, name in ((1, "逐项对照"), (5, "来源明细")):
        cell = style.span(ws, row, col, col + 3, "查看" + name, align="center", bg=style.MINT)
        style.link(cell, name, "A1")
    ws.row_dimensions[row].height = 31
    row += 2
    for n, note in enumerate(data.warnings, 1):
        bar(row, f"说明  {n:02d}", note)
        row += 1
    style.setup(ws, f"A1:H{row - 1}", landscape=False, one_page=True)


def _content(entry, fields):
    if not entry:
        return "—"
    if fields:
        return entry.describe(fields, compact=True)
    return entry.name


def _source(entry, n, label, status):
    terms = dict(entry.fields)
    more = "  ·  ".join(
        f"{k}  {v}"
        for k, v in entry.fields
        if k in {"图幅", "比例", "序号", "规格", "使用部位/说明", "等级"} and v
    )
    return (
        n,
        label,
        status,
        entry.section,
        entry.line,
        entry.code,
        entry.name,
        more or "—",
        "  ·  ".join([terms["布局"], terms["图层"]]),
        "\n".join(filter(None, (entry.handle, entry.position))),
    )


def write_catalog(data, path):
    book = Workbook()
    book.properties.creator = "图纸出表"
    pairs = book.create_sheet("逐项对照")
    source = book.create_sheet("来源明细")
    total = data.before.count + data.after.count
    style.table_header(
        pairs,
        "版本对照    /    目录与材料",
        "差异在前。点击对照号查两版来源。待配对项逐侧列出，不能直接视为增加或删除。未比较板件及几何形状。",
        PAIR,
        WIDTHS,
        freeze=3,
        count=len(data.changes),
    )
    style.table_header(
        source,
        "版本对照    /    来源明细",
        "点击对照号返回逐项对照。条次表示该来源清单中的顺序。文字句柄和坐标用于回图，请按来源版本定位。",
        SOURCE,
        SIZES,
        freeze=3,
        count=total,
    )
    source.sheet_view.zoomScale = 85
    cursor = style.HEAD_ROW
    starts = {}
    for n, change in enumerate(data.changes, 1):
        line = style.HEAD_ROW + n
        item = change.current
        starts.setdefault(item.section, line)
        values = (
            n,
            change.status,
            item.section,
            item.code or "—",
            "、".join(change.fields) or "—",
            _content(change.old, change.fields),
            _content(change.new, change.fields),
            change.reason,
        )
        _record(pairs, line, values, WIDTHS, n, change.status, 2)
        style.link(pairs.cell(line, 1), source.title, f"A{cursor + 1}")
        for label, entry in (("旧版", change.old), ("新版", change.new)):
            if entry is None:
                continue
            cursor += 1
            _record(source, cursor, _source(entry, n, label, change.status), SIZES, n, change.status, 3)
            style.link(source.cell(cursor, 1), pairs.title, f"A{line}")
    _home(book.active, data, starts)
    book.save(path)
    book.close()
    other = load_workbook(path, read_only=True)
    try:
        if (
            other["逐项对照"].max_row != style.HEAD_ROW + len(data.changes)
            or cursor != style.HEAD_ROW + total
            or other["来源明细"].max_row != cursor
        ):
            raise ValueError("目录核对行数与两版来源不符。")
    finally:
        other.close()
