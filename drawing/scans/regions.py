# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""局部重读。用户在预览图上框一条明细或一条标注，只有确认后才改动复核会话。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from .review import Review
from .types import MAX_TOTAL_BOXES, ScanSettings, Word

Rect = tuple[int, int, int, int]


@dataclass
class Selection:
    page: int
    rect: Rect
    text: str
    score: float | None
    records: list[dict]
    note: str = ""
    header: str = ""


def position(info):
    return tuple(info[k] for k in ("左", "上", "右", "下"))


def overlaps(one: Rect, other: Rect) -> bool:
    ax, ay, bx, by = one
    cx, cy, dx, dy = other
    return min(bx, dx) > max(ax, cx) and min(by, dy) > max(ay, cy)


def matching_header(review: Review, page, rect):
    """只在选区横跨同一张表的主要字段时才尝试原有列位置。"""
    x1, y1, x2, y2 = rect
    candidates = []
    for key, items in review.headers.items():
        line = review.lines[key]
        if line["页码"] != page or line["下"] > y1 + (y2 - y1) * 0.15:
            continue
        width = line["右"] - line["左"]
        if width <= 0:
            continue
        overlap = min(x2, line["右"]) - max(x1, line["左"])
        if overlap > 0.72 * width and overlap > 0.55 * (x2 - x1):
            candidates.append((line["下"], key, items))
    if not candidates:
        return "", []
    _, key, words = max(candidates)
    return key, words


def _read_image(path: Path, size, rect, *, table=False):
    width, height = size
    x1, y1, x2, y2 = rect
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError("框选区域不在图纸内。")
    with Image.open(path, formats=["JPEG"]) as image:
        if image.width * image.height > 32_000_000:
            raise ValueError("预览文件过大，请重新导出原始扫描件。")
        sx, sy = image.width / width, image.height / height
        crop = image.crop((int(x1 * sx), int(y1 * sy), math.ceil(x2 * sx), math.ceil(y2 * sy))).convert("RGB")
    if min(crop.size) < 6 or crop.width < 16:
        raise ValueError("选区太小，请框住一整行标注。")
    if table:
        factor = min(2.5, 3200 / max(crop.size), max(1, 1900 / max(crop.size)))
    else:
        factor = min(3.0, 2000 / max(crop.size), max(1, 112 / crop.height))
    if factor != 1:
        crop = crop.resize(tuple(max(10, round(v * factor)) for v in crop.size), Image.Resampling.LANCZOS)
    return ImageOps.expand(crop, border=18, fill="white")


def recognize_words(path: Path, page: int, size, rect: Rect, *, engine=None, table=False):
    from .pipeline import _engine, read_page
    from .rows import without_fragments

    image = _read_image(path, size, rect, table=table)
    page_data = read_page(image, page, ScanSettings(rotation="0"), engine or _engine(), straighten=False)
    x, y, x2, y2 = rect

    def coordinate(low, high, pixels, v):
        return round(low + (high - low) * min(1, max(0, (v - 18) / (pixels - 36))))

    words = []
    for word in without_fragments(page_data.words):
        left, right = (coordinate(x, x2, image.width, v) for v in (word.x1, word.x2))
        top, bottom = (coordinate(y, y2, image.height, v) for v in (word.y1, word.y2))
        if left < right and top < bottom:
            words.append(Word(word.text, word.score, left, top, right, bottom))
    return words


def recognize_selection(path: Path, page: int, size, rect: Rect, header=("", []), *, engine=None):
    from .rows import lines, read_single_row

    words = recognize_words(path, page, size, rect, engine=engine)
    groups = lines(words)
    if not groups:
        return Selection(page, rect, "", None, [], "未读到文字，可在选区手动补录。")
    if len(groups) > 1:
        text = "\n".join(" ".join(w.text for w in row) for row in groups)
        return Selection(
            page, rect, text, min(w.score for w in words), [], "选中了多行。请缩小选区，或按原图手动补录。"
        )
    key, fields = header
    result = read_single_row(groups[0], fields)
    use_header = key if result.kind == "表格" else ""
    return Selection(page, rect, result.raw, result.confidence, result.rows, result.warning, use_header)


def adopt(review: Review, rows: list[dict], selection: Selection, *, replace=None, manual=False):
    """一处新增定位对应一个或多个候选。替换仅允许同页有交集的一对一修订。"""
    if selection.page not in review.pages or len(review.lines) >= MAX_TOTAL_BOXES:
        raise ValueError("页面无效或已达到定位数量上限。")
    page = review.pages[selection.page]
    x1, y1, x2, y2 = selection.rect
    if not (0 <= x1 < x2 <= page["像素宽"] and 0 <= y1 < y2 <= page["像素高"]):
        raise ValueError("定位超出了原图。")
    if selection.header and (
        selection.header not in review.lines or review.lines[selection.header]["页码"] != selection.page
    ):
        raise ValueError("选区和表头不在同一页。")
    data = [{}] if manual else selection.records
    if not data:
        raise ValueError("未识别出一条完整明细，请重新框选或手动补录。")
    index = None
    if replace is not None:
        index = next((i for i, row in enumerate(rows) if row is replace), None)
        if index is None or len(data) != 1 or manual:
            raise ValueError("只能用一条候选替换当前明细。")
        target = review.lines[replace["图框ID"]]
        if target["页码"] != selection.page or not overlaps(position(target), selection.rect):
            raise ValueError("框选位置与当前明细不同，无法替换。")
    if len(rows) + len(data) - (index is not None) > MAX_TOTAL_BOXES:
        raise ValueError("复核行数已达上限。")
    prefix = f"P{selection.page:03d}-"
    serial = max((int(k.split("-")[-1]) for k in review.lines if k.startswith(prefix)), default=0) + 1
    anchor = f"{prefix}{serial:04d}"
    if serial > 99_999_999:
        raise ValueError("定位号已达上限。")
    title = "手工框选" if manual else "框选重读"
    note = selection.note
    if index is not None:
        note = "替换 " + replace["图框ID"] + "。" + note
    review.lines[anchor] = {
        "定位号": anchor,
        "页码": selection.page,
        "类型": title,
        "识别原文": selection.text or "手工补录",
        "置信度": selection.score,
        "核查提示": note or "框选后的明细请重新核对。",
        "关联标注": selection.header,
        "左": x1,
        "上": y1,
        "右": x2,
        "下": y2,
    }
    created = [{**r, "图框ID": anchor, "处理": "待核"} for r in data]
    if index is not None:
        rows[index] = created[0]
    else:
        rows.extend(created)
    return anchor
