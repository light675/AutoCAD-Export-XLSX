# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""报价和图纸清单共用的排版、打印及输入规则。"""

from __future__ import annotations

import math
import unicodedata
from datetime import date
from functools import lru_cache

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.hyperlink import Hyperlink

INK = "163E3B"
TEAL = "24665E"
MINT = "DFEEE9"
MIST = "F2F7F5"
GOLD = "D4B376"
PAPER = "FFFFFF"
TEXT = "203631"
MUTED = "506861"
RULE = "D6E2DD"
BLUE = "165C93"
INPUT = "E9F3FC"
AMBER = "8D4B0F"
WARN = "FFF0D8"
RED = "A03327"
ERROR = "FDE8E3"
FONT = "Microsoft YaHei"
MONEY = "#,##0.00;[Red](#,##0.00);0.00;@"
CNY = '"¥"#,##0.00;[Red]("¥"#,##0.00);"¥"0.00;@'
AREA = "#,##0.000"
COUNT = "#,##0"
DATE = "yyyy-mm-dd"
HEAD_ROW = 4


@lru_cache(maxsize=128)
def font(color, bold=False, size=10, underline=None):
    return Font(name=FONT, size=size, bold=bold, color=color, underline=underline)


@lru_cache(maxsize=32)
def fill(color):
    return PatternFill("solid", fgColor=color)


@lru_cache(maxsize=32)
def alignment(align, wrap, indent):
    return Alignment(horizontal=align, vertical="center", wrap_text=wrap, indent=indent)


@lru_cache(maxsize=32)
def rule(top, bottom, separator):
    return Border(
        top=Side(style="thin", color=top) if top else None,
        bottom=Side(style="thin", color=bottom) if bottom else None,
        right=Side(style="thin", color=separator) if separator else None,
    )


def put(
    ws,
    r,
    col,
    value=None,
    *,
    formula=False,
    bg=PAPER,
    color=TEXT,
    bold=False,
    size=10,
    align="left",
    wrap=False,
    indent=0,
    fmt=None,
    top=None,
    bottom=None,
    separator=None,
):
    cell = ws.cell(r, col)
    if isinstance(value, str) and not formula:
        # 图纸文字、CSV 字段和配置都按字面量写入，禁止被 Excel 解释为公式或错误。
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
        cell.data_type = "s"
    else:
        cell.value = value
    cell.font = font(color, bold, size)
    cell.fill = fill(bg)
    cell.alignment = alignment(align, wrap, indent)
    cell.border = rule(top, bottom, separator)
    if fmt:
        cell.number_format = fmt
    return cell


def span(ws, r, left, right, value=None, *, rows=1, **style):
    cell = put(ws, r, left, value, **style)
    if left != right or rows > 1:
        # 合并时 openpyxl 从左上角复制边框，先设样式可让打印边线贯穿整个区域。
        ws.merge_cells(start_row=r, start_column=left, end_row=r + rows - 1, end_column=right)
    return cell


def link(cell, sheet, address, *, dark=False):
    target = sheet.replace("'", "''")
    cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{target}'!{address}")
    cell.font = font(PAPER if dark else BLUE, False, 10, "single")


def widths(ws, values):
    for i, width in enumerate(values, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width


def display_width(text):
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F", "A") else 1 for ch in str(text))


def height_for(value, width, *, minimum=23):
    # Excel 不会对合并区域自动调整高度。把中英文宽度及显式换行都纳入估计。
    usable = max(4, width - 2)
    lines = sum(max(1, math.ceil(display_width(t) / usable)) for t in str(value).split("\n"))
    return min(400, max(minimum, 16 * lines + 6))


def numeric_format(value):
    if isinstance(value, date):
        return DATE
    if isinstance(value, (int, float)):
        if float(value).is_integer():
            return COUNT
        places = len(f"{value:.6f}".rstrip("0").split(".")[-1])
        return "#,##0." + "0" * places
    return None


def setup(ws, area, *, repeat=None, freeze=None, landscape=True, one_page=False):
    ws.sheet_view.showGridLines = False
    if freeze:
        ws.freeze_panes = freeze
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE if landscape else ws.ORIENTATION_PORTRAIT
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1 if one_page else 0
    ws.print_area = area
    ws.print_options.horizontalCentered = True
    if repeat:
        ws.print_title_rows = repeat
    margins = ws.page_margins
    margins.left = margins.right = 0.26
    margins.top, margins.bottom = 0.38, 0.47
    margins.header = margins.footer = 0.18
    ws.oddFooter.left.text = "&A"
    ws.oddFooter.right.text = "第 &P 页，共 &N 页"
    for part in (ws.oddFooter.left, ws.oddFooter.right):
        part.size = 9
        part.color = MUTED


def validate(ws, areas, *, options=None, positive=False):
    if options:
        check = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=False)
        check.error = "请选择列表中的值。"
    else:
        check = DataValidation(
            type="decimal",
            operator="greaterThan" if positive else "greaterThanOrEqual",
            formula1="0",
            allow_blank=True,
        )
        check.error = "请输入大于零的数字。" if positive else "请输入非负数字。"
    check.errorTitle = "请检查输入"
    check.errorStyle = "stop"
    check.showErrorMessage = True
    ws.add_data_validation(check)
    for area in areas:
        check.add(area)


def table_header(ws, title, subtitle, headers, sizes, *, freeze=1, count=0, title_end=None):
    widths(ws, sizes)
    last = len(sizes)
    limit = title_end or last
    ws.row_dimensions[1].height = 36
    ws.row_dimensions[2].height = height_for(subtitle, sum(sizes[:limit]) - 4, minimum=24)
    ws.row_dimensions[3].height = 6
    ws.row_dimensions[HEAD_ROW].height = 32
    if limit >= 4 and sum(sizes[: limit - 2]) >= 30:
        span(ws, 1, 1, limit - 2, title, bg=INK, color=PAPER, bold=True, size=15, indent=1)
        span(
            ws,
            1,
            limit - 1,
            limit,
            count,
            bg=TEAL,
            color=PAPER,
            bold=True,
            fmt='#,##0 "条记录"',
            align="right",
            indent=1,
        )
    else:
        span(ws, 1, 1, limit, title, bg=INK, color=PAPER, bold=True, size=14, wrap=True, indent=1)
        ws.row_dimensions[1].height = max(36, height_for(title, sum(sizes[:limit]) * 0.65))
    span(ws, 2, 1, limit, subtitle, bg=MIST, color=MUTED, wrap=True, indent=1, bottom=GOLD)
    if limit < last:
        span(ws, 1, limit + 1, last, "工艺与图纸来源", bg=INK, color=PAPER, bold=True, size=13, indent=1)
        span(
            ws,
            2,
            limit + 1,
            last,
            "保留图纸原文，便于按图框、布局和句柄复核。",
            bg=MIST,
            color=MUTED,
            indent=1,
            bottom=GOLD,
        )
    for c, label in enumerate(headers, 1):
        put(ws, HEAD_ROW, c, label, bg=TEAL, color=PAPER, bold=True, wrap=True, align="center", separator=PAPER)
    end = HEAD_ROW + count
    ws.auto_filter.ref = f"A{HEAD_ROW}:{get_column_letter(last)}{end}"
    setup(
        ws,
        f"A1:{get_column_letter(last)}{end}",
        repeat=f"1:{HEAD_ROW}",
        freeze=f"{get_column_letter(min(freeze + 1, last))}{HEAD_ROW + 1}",
    )
