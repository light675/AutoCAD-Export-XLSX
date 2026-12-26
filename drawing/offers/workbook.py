# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""客户用单页签价目单。只写可见值，不保留公式、链接、内部备注或源图信息。"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image
from openpyxl.worksheet.pagebreak import Break

from drawing.files import publish_copy
from drawing.print_layout import partition
from workbook_style import (
    CNY,
    INK,
    MINT,
    MIST,
    MONEY,
    MUTED,
    PAPER,
    RULE,
    TEAL,
    TEXT,
    height_for,
    put,
    setup,
    span,
    widths,
)

from .model import Offer, trimmed

HEADERS = ("序号", "编号", "产品 / 项目", "规格（mm）", "件数", "计费量", "单位", "单价（元）", "金额（元）")
NOTICE = "按实际计费量逐行计算，金额四舍五入至分。规格按长 × 宽 × 厚列示。"
COLUMNS = (7, 16, 27, 27, 8, 16, 9, 17, 19)


def _format(value, price=False):
    if price and value == value.quantize(type(value)(".01")):
        return MONEY
    number = trimmed(value)
    decimals = len(number.split(".")[1]) if "." in number else 0
    return "#,##0" + ("." + "0" * decimals if decimals else "")


def _heading(ws, identity):
    own = identity
    widths(ws, COLUMNS)
    ws.sheet_properties.tabColor = TEAL
    ws.sheet_view.zoomScale = 90
    start = 1
    if own.logo:
        img = Image(BytesIO(own.logo))
        img.width, img.height = 142, 57
        ws.add_image(img, "A1")
        start = 3
    span(ws, 1, start, 6, "定制产品报价单", size=18, bold=True, indent=1, color=PAPER, bg=INK)
    span(ws, 1, 7, 9, own.issued, size=12, bold=True, indent=1, align="right", color=PAPER, bg=TEAL)
    ws.row_dimensions[1].height = 45
    span(ws, 2, 1, 6, own.company or "产品报价", size=12, bold=True, bg=MINT, color=INK, indent=1, wrap=True)
    span(ws, 2, 7, 9, own.serial or "人民币  /  CNY", bg=MINT, color=TEAL, align="right", indent=1, wrap=True)
    ws.row_dimensions[2].height = max(height_for(own.company, 75, minimum=30), height_for(own.serial, 37))
    for r, key, text, other, value in (
        (3, "客户", own.customer, "业务联系", own.contact),
        (4, "项目", own.project, "币种", "人民币元"),
    ):
        span(ws, r, 1, 2, key, bg=MIST, color=TEAL, bold=True, align="center", bottom=RULE)
        span(ws, r, 3, 5, text or "—", wrap=True, indent=1, bottom=RULE)
        span(ws, r, 6, 7, other, bg=MIST, color=TEAL, bold=True, align="center", bottom=RULE)
        span(ws, r, 8, 9, value or "—", indent=1, wrap=True, bottom=RULE)
        ws.row_dimensions[r].height = max(28, height_for(text, 54), height_for(value, 30))
    for c, heading in enumerate(HEADERS, 1):
        put(ws, 5, c, heading, bg=INK if c != 9 else TEAL, color=PAPER, bold=True, align="center")
    ws.row_dimensions[5].height = 29


def _write(ws, offer):
    _heading(ws, offer.identity)
    for idx, item in enumerate(offer.items, 1):
        r = 5 + idx
        style = MINT if item.fee else (PAPER if idx % 2 else MIST)
        values = (
            idx,
            item.code or "—",
            item.name,
            item.size or "—",
            item.pieces,
            item.quantity,
            item.unit,
            item.price,
            item.amount,
        )
        formats = {6: _format(item.quantity), 8: _format(item.price, True), 9: MONEY}
        for c, value in enumerate(values, 1):
            align = "right" if c in (5, 6, 8, 9) else "left" if c == 3 else "center"
            put(
                ws,
                r,
                c,
                value,
                bg=style,
                color=MUTED if c == 1 else INK if c == 9 else TEXT,
                bold=c in (3, 9),
                align=align,
                wrap=c in (2, 3, 4, 7),
                bottom=RULE,
                fmt=formats.get(c),
            )
        ws.row_dimensions[r].height = max(26, *(height_for(values[c], COLUMNS[c] - 1) for c in (1, 2, 3, 6)))
    total = len(offer.items) + 6
    span(ws, total, 1, 7, "报价合计（人民币元）", indent=1, bg=INK, color=PAPER, bold=True, size=12)
    span(
        ws,
        total,
        8,
        9,
        offer.total,
        align="right",
        indent=1,
        bg=TEAL,
        color=PAPER,
        fmt=CNY,
        bold=True,
        size=14,
    )
    ws.row_dimensions[total].height = 38
    note = offer.identity.note.strip()
    row = total + 1
    if note:
        span(ws, row, 1, 2, "报价说明", bg=MINT, color=TEAL, bold=True, align="center")
        span(ws, row, 3, 9, note, indent=1, bg=MIST, wrap=True)
        ws.row_dimensions[row].height = height_for(note, 105, minimum=32)
        row += 1
    span(ws, row, 1, 9, NOTICE, indent=1, color=MUTED, wrap=True)
    ws.row_dimensions[row].height = 27
    row += 1
    span(ws, row, 1, 4, "供货方确认", color=INK, indent=1, bottom=RULE)
    span(ws, row, 6, 9, "客户确认", color=INK, indent=1, bottom=RULE)
    ws.row_dimensions[row].height = 41
    heights = [ws.row_dimensions[r].height for r in range(1, row + 1)]
    setup(ws, f"A1:I{row}", freeze="C6", repeat="5:5", one_page=sum(heights) <= 715)
    if sum(heights) > 715:
        for boundary in partition(
            heights[5 : total - 1], 538 - sum(heights[:5]), 538 - heights[4], sum(heights[total - 1 :])
        )[:-1]:
            ws.row_breaks.append(Break(id=5 + boundary))


def export_excel(offer: Offer, path: Path) -> Path:
    if Path(path).suffix.lower() != ".xlsx":
        raise ValueError("客户报价工作簿请保存为 .xlsx。")

    def write(target):
        book = Workbook()
        book.properties.creator = offer.identity.company or "图纸出表"
        book.properties.title = "定制产品报价单"
        book.active.title = "客户报价"
        _write(book.active, offer)
        book.save(target)
        book.close()

    return publish_copy(path, write)
