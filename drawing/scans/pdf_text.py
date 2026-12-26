# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只在纯文字 PDF 页上尝试原生字符定位。图像、隐藏文字、混排和异常字体回退到像素识别。"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass

from .rows import readings
from .types import MAX_BOXES, Word

MAX_CHARS = 36_000


@dataclass
class _Run:
    chars: list[str]
    left: int
    top: int
    right: int
    bottom: int

    def adjacent(self, x1, y1, x2, y2):
        height = max(self.bottom - self.top, y2 - y1)
        return (
            -0.55 * height <= x1 - self.right <= 0.75 * height
            and abs(y1 + y2 - self.top - self.bottom) < 0.92 * height
            and x2 > self.left
        )

    def extend(self, symbol, left, top, right, bottom):
        self.chars.append(symbol)
        self.left = min(self.left, left)
        self.top = min(self.top, top)
        self.right = max(self.right, right)
        self.bottom = max(self.bottom, bottom)

    def word(self):
        # PDF 字符没有 OCR 置信度。内部值仅供行排序，对外的分数保持空白。
        return Word("".join(self.chars).strip(), 1.0, self.left, self.top, self.right, self.bottom)


def _box(text, index, coords, image):
    left, bottom, right, top = text.get_charbox(index, loose=True)
    if not all(math.isfinite(n) for n in (left, bottom, right, top)):
        raise ValueError("无效的字符坐标")
    x1, y1 = coords.to_bitmap(left, top)
    x2, y2 = coords.to_bitmap(right, bottom)
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(image.width, x2), min(image.height, y2)
    if x2 <= x1 or y2 <= y1:
        raise ValueError("字符位于可见页外")
    return x1, y1, x2, y2


def _read(text, coords, image):
    import pypdfium2.raw as raw

    n = text.count_chars()
    if not 4 <= n <= MAX_CHARS:
        return []
    current = None
    pieces = []
    space = False
    for i in range(n):
        symbol = chr(raw.FPDFText_GetUnicode(text, i))
        if symbol.isspace():
            if current and (symbol in "\t\r\n" or raw.FPDFText_IsGenerated(text, i) or space):
                pieces.append(current.word())
                current = None
            space = True
            continue
        if (
            symbol == "\ufffd"
            or unicodedata.category(symbol).startswith("C")
            or raw.FPDFText_HasUnicodeMapError(text, i) != 0
            or abs(raw.FPDFText_GetCharAngle(text, i)) > 0.01
        ):
            return []
        obj = raw.FPDFText_GetTextObject(text, i)
        if not obj or raw.FPDFTextObj_GetTextRenderMode(obj) not in (
            raw.FPDF_TEXTRENDERMODE_FILL,
            raw.FPDF_TEXTRENDERMODE_STROKE,
            raw.FPDF_TEXTRENDERMODE_FILL_STROKE,
        ):
            return []
        box = _box(text, i, coords, image)
        if current and current.adjacent(*box):
            current.extend((" " if space else "") + symbol, *box)
        else:
            if current:
                pieces.append(current.word())
            current = _Run([symbol], *box)
        space = False
    if current:
        pieces.append(current.word())
    return pieces


def _visible(words, image):
    # 不采用纯白、完全遮盖或反复重绘的文本框。限制像素总量，避免重叠大框拖慢页面。
    if sum(w.width * w.height for w in words) > 2 * image.width * image.height:
        return False
    seen = set()
    for word in words:
        key = (word.text, *word.box)
        if key in seen:
            return False
        seen.add(key)
        with image.crop(word.box) as sample:
            if not any(hi - lo > 14 for lo, hi in sample.getextrema()):
                return False
    return True


def native_words(page, bitmap, image) -> list[Word]:
    """保留和位图相同的坐标系。任何字符解码或可见性疑点都改走整页 OCR。"""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    try:
        if page.get_rotation() or raw.FPDFPage_GetAnnotCount(page):
            return []
        if next(page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]), None) is not None:
            return []
        text = page.get_textpage()
        try:
            words = _read(text, bitmap.get_posconv(page), image)
        finally:
            text.close()
        if not words or len(words) > MAX_BOXES or not _visible(words, image):
            return []
        # 少量页眉或水印不能证明正文可提取，避免丢失转曲的板件明细。
        if not any(row.rows for row in readings(words)):
            return []
        return words
    except (AttributeError, ValueError, OverflowError, pdfium.PdfiumError):
        return []
