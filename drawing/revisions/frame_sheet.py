# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""原报价不移动行号，在独立的对照页显示差异和返回链接。"""

from __future__ import annotations

import workbook_style as style

from .frames import comparisons, from_lines

TITLE = "图框差异"


def _frame(item):
    return item.frame + ("\n" + item.day if item.day else "")


def _describe(part):
    if not part:
        return "—"
    return f"{part.name or '缺名称'}\n{part.measurement}"


def _caption(delta):
    if not delta.fields:
        return "本行明细相同，位置另核"
    return delta.detail


def _entries(sets):
    for n, pair in enumerate(sets, 1):
        left, right = pair.a[0], pair.b[0]
        for diff in pair.compare():
            yield (
                n,
                left.code or "无编号",
                _frame(left),
                _frame(right),
                diff.label,
                _describe(diff.left),
                _describe(diff.right),
                _caption(diff),
                diff.left.quote if diff.left else None,
                diff.right.quote if diff.right else None,
            )


def write_frame_changes(workbook, lines, start, quote):
    sets = list(comparisons(from_lines(lines, start)))
    if not sets:
        return
    entries = list(_entries(sets))
    header = (
        "组",
        "部件编号",
        "左图框",
        "右图框",
        "对照结果",
        "左框明细  /  mm",
        "右框明细  /  mm",
        "变化与核对说明",
        "左报价行",
        "右报价行",
    )
    widths = (7, 14, 16, 16, 15, 31, 31, 32, 12, 12)
    sheet = workbook.create_sheet(TITLE)
    sheet.sheet_properties.tabColor = "D69B4A"
    sheet.sheet_view.zoomScale = 85
    style.table_header(
        sheet,
        "图框差异    /    导出时记录",
        f"共 {len(sets)} 组。同客户、同日的冲突编号按图框比较。无编号仅列同客户整框明细相同者。差值按右减左。点报价行可回到对应明细。",
        header,
        widths,
        freeze=2,
        count=len(entries),
    )
    style.span(
        sheet,
        3,
        1,
        10,
        "左框仅作对照，不表示应选版本。仅单侧出现可能是无法唯一配对。相同用料可能装在不同位置，请查原图后决定。",
        bg=style.WARN,
        color=style.AMBER,
        wrap=True,
        indent=1,
    )
    sheet.row_dimensions[3].height = 27
    previous = 0
    for r, values in enumerate(entries, 5):
        group = values[0]
        same = values[4] == "相同"
        stripe = style.MIST if group % 2 else style.PAPER
        height = 36
        for c, (value, width) in enumerate(zip(values, widths, strict=True), 1):
            if isinstance(value, str):
                if len(value) > 240:
                    value = value[:226] + "…请查台账"
                height = max(height, style.height_for(value, width - 3))
            fill = (style.MINT if same else style.WARN) if c == 5 else stripe
            color = style.TEAL if c == 5 and same else style.AMBER if c == 5 else style.TEXT
            cell = style.put(
                sheet,
                r,
                c,
                value,
                bg=fill,
                color=color,
                bold=c in (2, 5),
                wrap=True,
                align="left" if c in (6, 7, 8) else "center",
                indent=1 if c in (6, 7, 8) else 0,
                top=style.RULE if group != previous else None,
            )
            if c in (9, 10) and value:
                style.link(cell, quote, f"M{value}")
        sheet.row_dimensions[r].height = height
        previous = group
