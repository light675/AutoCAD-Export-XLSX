# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只根据像素留白和分段复读恢复相邻公式之间丢失的空格，不能靠“合理尺寸”拆数字。"""

from __future__ import annotations

import re
from dataclasses import replace

from cutlist_parser import normalize_text, parse_block_cutlist

from .types import Word

_SEP = r"[*×xX✕✖∗]"
_CHAIN = re.compile(rf"=\s*\d+\s*{_SEP}\s*\d+(?:\.\d+)?\s*{_SEP}\s*\d+(?:\.\d+)?\s*=")


def merged_quantities(text: str) -> bool:
    clean = normalize_text(text)
    return clean.count("=") >= 2 and len(re.findall(_SEP, clean)) >= 4 and bool(_CHAIN.search(clean))


def _gaps(crop, count):
    import cv2
    import numpy as np

    h, w = crop.shape[:2]
    if h < 6 or w < 4 * h or not 1 <= count <= 7:
        return []
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    columns = np.flatnonzero(ink.any(axis=0))
    if len(columns) < count + 1:
        return []
    gaps = sorted(
        ((int(b - a - 1), int((a + b) // 2)) for a, b in zip(columns, columns[1:]) if b - a > 2), reverse=True
    )
    if len(gaps) < count or gaps[count - 1][0] < max(3, h * 0.32):
        return []
    if len(gaps) > count and gaps[count - 1][0] < 1.18 * gaps[count][0]:
        return []
    return sorted(center for _, center in gaps[:count])


def separate(word: Word, image, recognize) -> Word:
    """只有独立识别的数字、符号、文字全部相同，且每段都含一条明确数量的公式时才插入空格。"""
    from .imaging import Region

    text = normalize_text(word.text)
    crop = image[word.y1 : word.y2, word.x1 : word.x2]
    breaks = _gaps(crop, text.count("=") - 1)
    if not breaks:
        return word
    xs = [0, *breaks, word.width]
    boxes = [Region(a, 0, b, word.height, word.score) for a, b in zip(xs, xs[1:])]
    if any(b.width < 2 * b.height for b in boxes):
        return word
    chunks = recognize(crop, boxes)
    if len(chunks) != len(boxes):
        return word
    joined = " ".join(c.text for c in sorted(chunks, key=lambda c: c.x1))
    if "".join(normalize_text(joined).split()) != "".join(text.split()) or merged_quantities(joined):
        return word
    for chunk in chunks:
        parts, misses = parse_block_cutlist(chunk.text)
        if misses or len(parts) != 1 or parts[0]["qty_src"] == "未写默认1":
            return word
    score = min(word.score, *(c.score for c in chunks))
    return replace(word, text=joined, score=score)
