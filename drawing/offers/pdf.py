# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""A4 客户报价。按真实字体度量排版，预览与另存使用同一份 PDF 字节。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import RLock

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from drawing.files import publish_copy
from drawing.print_layout import partition

from .model import Offer
from .workbook import HEADERS, NOTICE

W, H = A4
MARGIN = 34
RIGHT = W - MARGIN
BODY = W - 2 * MARGIN
BOTTOM = H - 58
SIZES = (26, 49, 94, 91, 31, 62, 34, 66, BODY - 453)
REGULAR = "OfferRegular"
BOLD = "OfferBold"
INK = "#163A37"
TEXT = "#203C39"
TEAL = "#007564"
MUTED = "#536D69"
MIST = "#F1F6F4"
PALE = "#E0F1EA"
WHITE = "#FFFFFF"
RULE = "#D9E6E1"
_FONT_LOCK = RLock()


def _fonts():
    if {REGULAR, BOLD} <= set(pdfmetrics.getRegisteredFontNames()):
        return
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    options = [
        (fonts / "msyh.ttc", fonts / "msyhbd.ttc"),
        (fonts / "simhei.ttf", fonts / "simhei.ttf"),
        (fonts / "simsun.ttc", fonts / "simsun.ttc"),
        (Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),) * 2,
        (Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),) * 2,
    ]
    if custom := os.environ.get("CAD_EXPORT_CJK_FONT"):
        options.insert(0, (Path(custom),) * 2)
    for normal, bold in options:
        if normal.is_file():
            try:
                pair = [
                    TTFont(REGULAR, str(normal), subfontIndex=0),
                    TTFont(BOLD, str(bold if bold.is_file() else normal), subfontIndex=0),
                ]
                if any(ord("报") not in f.face.charWidths for f in pair):
                    continue
                for f in pair:
                    pdfmetrics.registerFont(f)
                return
            except (OSError, ValueError):
                continue
    raise ValueError(
        "找不到可嵌入的中文 TrueType 字体。请启用微软雅黑或设置 CAD_EXPORT_CJK_FONT，仍可导出 Excel。"
    )


def _wrap(text, width, font, size):
    """中文逐字测量，窄列内的长编号也能断行。"""
    result = []
    for para in str(text).split("\n"):
        s = ""
        used = 0.0
        for c in para:
            w = pdfmetrics.stringWidth(c, font, size)
            if used + w > width and s:
                result.append(s.rstrip())
                s = ""
                used = 0
            if c.isspace() and not s:
                continue
            s += c
            used += w
        result.append(s.rstrip())
    return result


@dataclass
class Label:
    lines: list[str]
    font: str
    size: float

    @property
    def height(self):
        return len(self.lines) * self.size * 1.42


def label(value, width, size=9.2, bold=False, single=False):
    text = str(value)
    font = BOLD if bold else REGULAR
    if single:
        length = pdfmetrics.stringWidth(text, font, size)
        if length > width:
            size *= width / length
        if size < 6.1:
            raise ValueError("某个数字或字段过长，无法可靠地在 PDF 中排印。请缩短内容或使用 Excel。")
        lines = [text]
    else:
        lines = _wrap(text, width, font, size)
    return Label(lines, font, size)


def _rect(c, x, top, width, height, color):
    c.setFillColor(HexColor(color))
    c.rect(x, H - top - height, width, height, stroke=0, fill=1)


def _put(c, title, x, top, width, height, color=TEXT, align="left"):
    c.setFillColor(HexColor(color))
    c.setFont(title.font, title.size)
    y = H - top - (height - title.height) / 2 - title.size * 1.04
    glyphs = pdfmetrics.getFont(title.font).face.charWidths
    for line in title.lines:
        bad = next((ch for ch in line if ord(ch) not in glyphs), None)
        if bad:
            raise ValueError(f"当前中文字体没有字符「{bad}」。为避免缺字，请更换字体、调整文字或导出 Excel。")
        if align == "right":
            c.drawRightString(x + width, y, line)
        elif align == "center":
            c.drawCentredString(x + width / 2, y, line)
        else:
            c.drawString(x, y, line)
        y -= title.size * 1.42


def _header(c, offer, first):
    data = offer.identity
    start = MARGIN + (77 if data.logo else 0)
    company = label(data.company or "定制产品", RIGHT - start - 155, 11.8, True)
    height = max(34, company.height + 4)
    if c:
        _rect(c, MARGIN, 24, BODY, 3.4, TEAL)
        if data.logo:
            c.drawImage(
                ImageReader(BytesIO(data.logo)),
                MARGIN,
                H - 34 - height / 2 - 15,
                72,
                30,
                mask="auto",
                preserveAspectRatio=True,
            )
        _put(c, company, start, 34, RIGHT - start - 155, height, INK)
        _put(c, label(data.issued, 148, 10, single=True), RIGHT - 148, 34, 148, height, MUTED, "right")
    y = 34 + height
    title = label("定制产品报价单" if first else "报价明细（续）", 300, 21 if first else 15, True)
    if c:
        _put(c, title, MARGIN, y, 300, 41 if first else 28, INK)
        if data.serial:
            _put(
                c,
                label(data.serial, 215, 9, single=True),
                RIGHT - 215,
                y,
                215,
                41 if first else 28,
                TEAL,
                "right",
            )
    y += 50 if first else 38
    if first:
        details = [("客户", data.customer or "—"), ("项目", data.project or "—")]
        if data.contact:
            details.append(("业务联系", data.contact))
        width = BODY - 190
        texts = [(k, label(v, width - 54, 9.2)) for k, v in details]
        box = max(64, sum(t.height + 7 for k, t in texts) + 16)
        if c:
            _rect(c, MARGIN, y, BODY, box, MIST)
            _rect(c, RIGHT - 170, y, 170, box, PALE)
            top = y + 8
            for key, value in texts:
                h = value.height + 7
                _put(c, label(key, 41, 8.2, True), MARGIN + 10, top, 41, h, MUTED)
                _put(c, value, MARGIN + 56, top, width - 54, h, INK)
                top += h
            _put(
                c,
                label("报价合计  /  人民币元", 145, 8.6),
                RIGHT - 157,
                y + box / 2 - 23,
                144,
                17,
                TEAL,
                "right",
            )
            _put(
                c,
                label(f"¥ {offer.total:,.2f}", 146, 17.5, True, True),
                RIGHT - 158,
                y + box / 2 - 4,
                145,
                28,
                INK,
                "right",
            )
        y += box + 16
    if c:
        _rect(c, MARGIN, y, BODY, 28, INK)
        _rect(c, RIGHT - SIZES[-1], y, SIZES[-1], 28, TEAL)
        x = MARGIN
        for col, width in zip(HEADERS, SIZES):
            t = label(col, width - 6, 8.5, True, True)
            _put(c, t, x + 3, y, width - 6, 28, WHITE, "center")
            x += width
    return y + 28


def _row(item, number):
    labels = []
    for i, (field, width) in enumerate(zip(item.display(number), SIZES)):
        labels.append(label(field, width - 8, 8.8 if i != 2 else 9.3, i in (2, 8), i not in (1, 2, 3, 6)))
    return labels, max(25, max(t.height for t in labels) + 9)


def _detail(c, labels, y, height, idx, item):
    _rect(c, MARGIN, y, BODY, height, PALE if item.fee else MIST if idx % 2 else WHITE)
    x = MARGIN
    for i, (title, width) in enumerate(zip(labels, SIZES)):
        where = "right" if i in (4, 5, 7, 8) else "left" if i == 2 else "center"
        _put(c, title, x + 4, y, width - 8, height, INK if i == 8 else MUTED if i == 0 else TEXT, where)
        x += width
    _rect(c, MARGIN, y + height - 0.4, BODY, 0.4, RULE)


def _closing(c, offer, y):
    if c:
        _rect(c, MARGIN, y, BODY, 35, INK)
        _put(
            c,
            label(f"报价合计     {offer.products} 项产品   ·   {offer.fees} 项费用", 310, 10, True),
            MARGIN + 11,
            y,
            310,
            35,
            WHITE,
        )
        _put(c, label(f"¥ {offer.total:,.2f}", 172, 14, True, True), RIGHT - 187, y, 175, 35, WHITE, "right")
    y += 42
    if offer.identity.note.strip():
        note = label(offer.identity.note.strip(), BODY - 68, 9)
        ht = note.height + 15
        if c:
            _rect(c, MARGIN, y, BODY, ht, MIST)
            _put(c, label("报价说明", 42, 9, True), MARGIN + 8, y, 42, ht, TEAL)
            _put(c, note, MARGIN + 56, y, BODY - 68, ht)
        y += ht + 4
    if c:
        _put(c, label(NOTICE, BODY, 8.5), MARGIN, y, BODY, 21, MUTED)
        for x, title in ((MARGIN, "供货方确认"), (RIGHT - BODY * 0.43, "客户确认")):
            _put(c, label(title, 74, 9.8, True), x, y + 29, 74, 25, INK)
            _rect(c, x, y + 64, BODY * 0.43, 0.8, "#A9C1BA")
    return y + 70


def _footer(c, page, count):
    y = H - 44
    _rect(c, MARGIN, y, BODY, 0.7, RULE)
    _put(c, label("定制产品报价单    /    金额单位  元", 280, 8), MARGIN, y + 4, 280, 21, MUTED)
    _put(
        c,
        label(f"第 {page} 页    /    共 {count} 页", 150, 8.6, True),
        RIGHT - 150,
        y + 4,
        150,
        21,
        TEAL,
        "right",
    )


def pdf_bytes(offer: Offer) -> bytes:
    """TrueType 字库和子集生成器由 ReportLab 共享，避免同时注册和渲染。"""
    with _FONT_LOCK:
        _fonts()
        first = _header(None, offer, True)
        later = _header(None, offer, False)
        closing = _closing(None, offer, 0)
        rows = [_row(item, i + 1) for i, item in enumerate(offer.items)]
        cuts = partition([h for _, h in rows], BOTTOM - first, BOTTOM - later, closing)
        buffer = BytesIO()
        doc = Canvas(buffer, pagesize=A4, pageCompression=1, invariant=1)
        doc.setCreator("图纸出表")
        doc.setAuthor(offer.identity.company)
        doc.setTitle("定制产品报价单")
        start = 0
        for i, end in enumerate(cuts, 1):
            y = _header(doc, offer, i == 1)
            for j in range(start, end):
                labels, height = rows[j]
                _detail(doc, labels, y, height, j, offer.items[j])
                y += height
            if end == len(rows):
                y = _closing(doc, offer, y)
            if y > BOTTOM + 0.01:
                raise ValueError("单条明细或报价说明过长，无法放入 A4。请缩短文字或使用 Excel。")
            _footer(doc, i, len(cuts))
            doc.showPage()
            start = end
        doc.save()
        return buffer.getvalue()


def save_pdf(payload: bytes, path: Path) -> Path:
    if Path(path).suffix.lower() != ".pdf" or not payload.startswith(b"%PDF-"):
        raise ValueError("请选择有效的 PDF 文件名并重新预览。")
    return publish_copy(path, lambda target: target.write_bytes(payload))
