# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""版本对照清单。变化、来源、比较范围分别列出，可离线追溯，不修改原表。"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook

import workbook_style as style
from drawing.files import publish_copy

from .model import Comparison
from .presentation import action_basis, action_headline, brief

COLORS = {
    "新增": (style.MINT, style.TEAL),
    "减少": (style.ERROR, style.RED),
    "待配对": (style.WARN, style.AMBER),
    "变更": (style.INPUT, style.BLUE),
    "一致": (style.MIST, style.MUTED),
    "计入": (style.MINT, style.TEAL),
    "待核": (style.WARN, style.AMBER),
    "排除": (style.ERROR, style.RED),
}

HEAD = ("对照号", "状态", "编号", "名称", "变动项", "旧版", "新版", "对应依据与提示")
WIDTH = (10, 13, 16, 23, 16, 30, 30, 39)
SOURCE = (
    "对照号",
    "版本",
    "状态",
    "来源位置",
    "编号",
    "名称",
    "长 × 宽 × 厚 / mm",
    "件数",
    "单位",
    "单价",
    "材料",
    "备注 / 工艺",
    "处理",
    "核查说明",
    "图框句柄",
    "客户",
    "标题",
    "原文",
)
SIZES = (10, 10, 13, 21, 16, 22, 27, 9, 10, 12, 18, 36, 11, 32, 16, 22, 28, 56)


def _overview(ws, data):
    ws.title = "版次概览"
    style.widths(ws, [17, 17, 17, 17, 17, 17])
    ws.sheet_properties.tabColor = style.INK

    def bar(r, label, desc):
        style.span(ws, r, 1, 1, label, bold=True, color=style.TEAL, bg=style.MINT, align="center", wrap=True)
        style.span(ws, r, 2, 6, desc, color=style.TEXT, bg=style.MIST, wrap=True, indent=1)
        ws.row_dimensions[r].height = style.height_for(desc, 73, minimum=31)

    style.span(
        ws,
        1,
        1,
        6,
        "图纸出表    /    板件版本对照",
        bg=style.INK,
        color=style.PAPER,
        bold=True,
        size=18,
        indent=1,
    )
    ws.row_dimensions[1].height = 45
    for i, (name, doc) in enumerate((("旧版", data.before), ("新版", data.after)), 2):
        bar(i, f"{name} · {len(doc.parts):,} 行", doc.path.name + "\n文件指纹前 12 位    " + doc.digest[:12])
    ws.row_dimensions[4].height = 10
    groups = (("新增", "变更"), ("减少", "待配对"), ("一致", None))
    stats = data.counts
    for index, group in enumerate(groups):
        r = 5 + index * 2
        ws.row_dimensions[r].height = 23
        ws.row_dimensions[r + 1].height = 34
        for c, key in zip((1, 4), group, strict=True):
            bg, color = COLORS.get(key, (style.INK, style.PAPER))
            v = stats[key] if key else len(data.after.parts) - len(data.before.parts)
            style.span(
                ws, r, c, c + 2, key or "明细行数净变化", bg=bg, color=color, align="center", bold=True
            )
            style.span(
                ws,
                r + 1,
                c,
                c + 2,
                str(v) if key or not v else f"{v:+d}",
                bg=bg,
                color=color,
                size=15,
                align="center",
                bold=True,
                bottom=style.PAPER,
            )
    ws.row_dimensions[11].height = 11
    bar(
        12, "对照口径", "只比较拆单明细，保留重复数量及长宽方向。新增和减少指清单行，不代表已确认的现场增减。"
    )
    bar(
        13,
        "重点核查",
        "先查待配对和处理状态，再查名称、尺寸、件数、单位、单价、材料与工艺。未计算安装费、运输费等费用。",
    )
    bar(14, "来源", "按对照号查阅两版的原始位置、工艺及图框。图纸识别范围、版本选择及漏读都可能产生差异。")
    bar(15, "计入对照", action_headline(data))
    for n, warning in enumerate(data.warnings, 16):
        bar(n, "提示", warning)
    r = 16 + len(data.warnings)
    ws.row_dimensions[r].height = 37
    links = ["差异清单", "来源明细"]
    if data.action_changes:
        links.insert(1, "处理变化")
    span = 6 // len(links)
    for c, title in zip(range(1, 7, span), links, strict=True):
        cell = style.span(ws, r, c, c + span - 1, "查看" + title, bg=style.MINT, align="center")
        style.link(cell, title, "A1")
    style.setup(ws, f"A1:F{r}", landscape=False, one_page=True)


def _record(ws, r, data, widths, key, status, color_at):
    height = 24
    for c, (value, w) in enumerate(zip(data, widths, strict=True), 1):
        bg = style.PAPER if key % 2 else style.MIST
        color = style.TEXT
        if c == color_at:
            bg, color = COLORS[status]
        center = w < 20
        style.put(
            ws,
            r,
            c,
            value,
            color=color,
            bg=bg,
            wrap=True,
            bottom=style.RULE,
            bold=c == color_at,
            align="center" if center else "left",
            indent=0 if center else 1,
        )
        if value and (isinstance(value, str) or not center):
            height = max(height, style.height_for(value, w - 3))
    ws.row_dimensions[r].height = min(320, height)


def _actions(book, data):
    rows = data.action_changes
    if not rows:
        return
    ws = book.create_sheet("处理变化")
    widths = (10, 15, 20, 24, 24, 23, 35, 35)
    style.table_header(
        ws,
        "两版计入与待核对照",
        action_headline(data) + "\n仅列已配对项，新增、减少和待配对请查差异清单。单击对照号查看两版来源。",
        ("对照号", "编号", "部件名称", "旧版位置", "新版位置", "旧版 → 新版", "旧版处理依据", "新版处理依据"),
        widths,
        freeze=2,
        count=len(rows),
    )
    start = style.HEAD_ROW
    source_row = style.HEAD_ROW + 1
    for key, row in enumerate(data.changes, 1):
        if row.action_changed:
            start += 1
            _record(
                ws,
                start,
                (
                    key,
                    row.current.code,
                    row.current.name,
                    row.old.location_text(),
                    row.new.location_text(),
                    f"{row.old.action} → {row.new.action}",
                    action_basis(row.old),
                    action_basis(row.new),
                ),
                widths,
                start,
                row.new.action,
                6,
            )
            style.link(ws.cell(start, 1), "来源明细", f"A{source_row}")
        source_row += int(row.old is not None) + int(row.new is not None)


def _write(data: Comparison, path: Path):
    book = Workbook()
    book.properties.creator = "图纸出表"
    _overview(book.active, data)
    change = book.create_sheet("差异清单")
    sources = book.create_sheet("来源明细")
    style.table_header(
        change,
        "版本对照    /    差异清单",
        "仅列出有变化或无法唯一对应的记录。按对照号查两版原始行，待配对记录分开列示。",
        HEAD,
        WIDTH,
        freeze=3,
        count=len(data.changed),
    )
    style.table_header(
        sources,
        "版本对照    /    来源明细",
        "同一对照号可对应旧版、新版各一行。单价仅比较来源中的可读数字，不代入预设单价。打印至处理列，原文等信息请在工作簿中查看。",
        SOURCE,
        SIZES,
        title_end=13,
        freeze=3,
        count=len(data.before.parts) + len(data.after.parts),
    )
    sources.sheet_view.zoomScale = 85
    pos = cur = style.HEAD_ROW
    for key, row in enumerate(data.changes, 1):
        part = row.current
        if row.status != "一致":
            cur += 1
            _record(
                change,
                cur,
                (
                    key,
                    row.status,
                    part.code,
                    part.name,
                    "、".join(row.fields) or "—",
                    brief(row, row.old),
                    brief(row, row.new),
                    row.reason,
                ),
                WIDTH,
                key,
                row.status,
                2,
            )
        for title, p in (("旧版", row.old), ("新版", row.new)):
            if not p:
                continue
            pos += 1
            _record(
                sources,
                pos,
                (
                    key,
                    title,
                    row.status,
                    p.location_text(),
                    p.code,
                    p.name,
                    p.dimensions,
                    p.pieces,
                    p.unit,
                    p.price,
                    p.material,
                    p.process,
                    p.action,
                    p.reason,
                    p.handle,
                    p.customer,
                    p.title,
                    p.raw,
                ),
                SIZES,
                key,
                row.status,
                3,
            )
    sources.print_area = f"A1:M{pos}"
    _actions(book, data)
    book.save(path)
    book.close()
    saved = load_workbook(path, read_only=True)
    try:
        if (
            (data.action_changes and saved["处理变化"].max_row != style.HEAD_ROW + len(data.action_changes))
            or saved["差异清单"].max_row != cur
            or saved["来源明细"].max_row != pos
            or pos - style.HEAD_ROW != len(data.before.parts) + len(data.after.parts)
        ):
            raise ValueError("清单行数与原始明细不符，未保存。")
    finally:
        saved.close()


def export_comparison(data: Comparison, target: Path) -> Path:
    if Path(target).suffix.lower() != ".xlsx":
        raise ValueError("版本差异请保存为 XLSX。")

    def write(path):
        data.check_current()
        if data.is_catalog:
            from .catalog_book import write_catalog

            write_catalog(data, path)
        else:
            _write(data, path)
        data.check_current()

    return publish_copy(Path(target), write)
