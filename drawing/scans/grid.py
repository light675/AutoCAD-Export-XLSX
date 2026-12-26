# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""按用户框选区域恢复缺表头的明细表。每个文字框按其中心归列，不顺移空格。"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from statistics import median

from cutlist_parser import normalize_text
from drawing.columns import DIMS, Field, dimension_header

from .header import boundaries, combine_headers
from .regions import Rect, Selection, adopt, position, recognize_words
from .review import EDITABLE, Review
from .rows import lines, read_cells
from .types import MAX_TOTAL_BOXES, Word

LABELS = ("", "部件编号", "部件名称", *DIMS, "规格", "数量", "备注/工艺")
MAX_COLUMNS = 24
MAX_LINES = 200
MAX_CELLS = 2400


class EmptyArea(ValueError):
    """选区内没有缓存文字，可退回到图像识别。"""


@dataclass(frozen=True)
class Area:
    page: int
    rect: Rect
    rows: list[list[Word]]
    native: bool = False

    @classmethod
    def select(cls, page, rect, words, *, native=False):
        left, top, right, bottom = rect
        cells = [w for w in words if left <= w.cx < right and top <= w.cy < bottom]
        if not cells:
            raise EmptyArea("选区没有识别到文字。请扩大选区或使用框选重读。")
        if len(cells) > MAX_CELLS:
            raise ValueError("选区文字过多，请缩小到一张表的部分行。")
        rows = combine_headers(lines(cells))
        if len(rows) > MAX_LINES:
            raise ValueError(f"一次最多重排 {MAX_LINES} 行，请分段框选。")
        return cls(page, rect, rows, native)


@dataclass(frozen=True)
class Layout:
    cuts: tuple[int, ...]
    names: tuple[str, ...]
    units: tuple[str, ...] = ()

    def validate(self, rect):
        left, _, right, _ = rect
        if not 1 <= len(self.names) <= MAX_COLUMNS or len(self.cuts) + 1 != len(self.names):
            raise ValueError("表格列数无效，请重新分列。")
        if self.units and (
            len(self.units) != len(self.names)
            or any(u not in {"", "mm", "m", "cm", "毫米", "公分", "厘米", "米"} for u in self.units)
        ):
            raise ValueError("表格与单位列数不符。")
        edges = (left, *self.cuts, right)
        if any(a >= b for a, b in zip(edges, edges[1:])):
            raise ValueError("分隔线必须从左到右排列在选区内。")
        labels = [key for key in self.names if key]
        if any(key not in LABELS for key in labels):
            raise ValueError("请选择已有的字段名。")
        if len(labels) != len(set(labels)):
            raise ValueError("同一字段只能指定一列，请调整重复列。")
        if "规格" in labels and set(labels).intersection(DIMS):
            raise ValueError("请在整列规格或长宽厚分列中选择一种。")
        if not dimension_header(labels):
            raise ValueError("请指定长、宽和至少一个其他字段，或规格与编号、名称、数量之一。")


def reread_area(path, page, size, rect):
    words = recognize_words(path, page, size, rect, table=True)
    return Area.select(page, rect, words)


def _cuts(centers):
    return tuple(round((x + y) / 2) for x, y in zip(centers, centers[1:]))


def infer(area: Area) -> Layout:
    """优先使用选区内完整表头。无表头时只根据反复出现的间隙建议分界，字段由人指定。"""
    for row in area.rows[:4]:
        if fields := boundaries(row):
            if len(fields) <= MAX_COLUMNS:
                return Layout(
                    _cuts([x for x, _ in fields]),
                    tuple(f.key if f.key in LABELS else "" for _, f in fields),
                    tuple(f.unit for _, f in fields),
                )
    counts = Counter(len(row) for row in area.rows if 2 <= len(row) <= MAX_COLUMNS)
    if not counts:
        return Layout((), ("",))
    count = max(counts, key=lambda v: (counts[v], v))
    examples = [row for row in area.rows if len(row) == count]
    # 名称常靠左，金额常靠右，先找相邻文字的空白区。
    cuts = []
    for i in range(count - 1):
        a = median(r[i].x2 for r in examples)
        b = median(r[i + 1].x1 for r in examples)
        cuts.append(round((a + b) / 2))
    return Layout(tuple(cuts), ("",) * count)


@dataclass
class Proposal:
    words: list[Word]
    cells: list[str]
    reason: str
    selection: Selection | None = None
    replace: dict | None = None

    @property
    def rect(self):
        return (
            min(w.x1 for w in self.words),
            min(w.y1 for w in self.words),
            max(w.x2 for w in self.words),
            max(w.y2 for w in self.words),
        )


def _matching(rect, other):
    """同一行已有记录时，只有纵向重叠过半才计入。相邻行纸面边框可能相交。"""
    x, y, a, b = rect
    u, v, c, d = other
    return min(b, d) - max(y, v) > 0.50 * min(b - y, d - v) and min(a, c) - max(x, u) > 0.20 * min(
        a - x, c - u
    )


class Occupied:
    """框选前固定为当前复核页的定位。手改过、已计入、已排除和一框多行都禁止自动替换。"""

    def __init__(self, review: Review, rows: list[dict], page: int):
        self.spans = []
        originals = {r["图框ID"]: r for r in review.items}
        counts = Counter(r["图框ID"] for r in rows)
        for row in rows:
            key = row["图框ID"]
            entry = review.lines[key]
            if entry["页码"] != page:
                continue
            original = originals.get(key)
            replaceable = (
                row.get("处理") == "待核"
                and counts[key] == 1
                and original is not None
                and all(str(row.get(k, "")) == str(original.get(k, "")) for k in EDITABLE)
            )
            self.spans.append((position(entry), row if replaceable else None))

    def check(self, rect):
        return [r for other, r in self.spans if _matching(rect, other)]


def _project(area, row, layout, unit, available):
    buckets = [[] for _ in layout.names]
    collisions = set()
    for w in row:
        index = bisect_right(layout.cuts, w.cx)
        buckets[index].append(normalize_text(w.text).strip())
        for col, cut in enumerate(layout.cuts):
            if w.x1 + 0.25 * w.width < cut < w.x2 - 0.25 * w.width:
                collisions.update((col, col + 1))
    item = Proposal(row, [" ".join(cell) for cell in buckets], "")
    if boundaries(row):
        item.reason = "表头"
        return item
    if not available:
        item.reason = "未指定列"
        return item
    cells = defaultdict(list)
    spec = unit
    for i, key in enumerate(layout.names):
        if not key:
            continue
        if i in collisions:
            item.reason = "分隔线穿字"
            return item
        scale = (layout.units[i] if layout.units else "") or unit
        field = Field(key, scale)
        cells[key].extend(field.format(value) for value in buckets[i] if value)
        if key == "规格":
            spec = scale
    data = read_cells(row, cells, spec)
    if not data or not data.rows:
        item.reason = "缺少尺寸" if not data else "仅两项尺寸"
        return item
    item.reason = data.warning or "可加入"
    note = "按框选表格分列，未标单位按 " + unit + "。" + data.warning
    item.selection = Selection(
        area.page, item.rect, data.raw, None if area.native else data.confidence, data.rows, note
    )
    return item


def preview(area: Area, layout: Layout, occupied: Occupied, unit="mm"):
    if unit not in ("mm", "cm", "m"):
        raise ValueError("请选择毫米、厘米或米。")
    if len(layout.names) != len(layout.cuts) + 1 or len(layout.names) > MAX_COLUMNS:
        raise ValueError("列数有误。")
    try:
        layout.validate(area.rect)
        message = ""
    except ValueError as exc:
        message = str(exc)
    result = [_project(area, row, layout, unit, not message) for row in area.rows]
    for item in result:
        if not item.selection:
            continue
        hits = occupied.check(item.rect)
        if hits:
            if len(hits) == 1 and hits[0] is not None:
                item.replace = hits[0]
                item.reason = "已有待核"
            else:
                item.selection = None
                item.reason = "已有记录"
    return result, message


def accept(review: Review, rows: list[dict], selected: list[Proposal]) -> list[str]:
    """暂存全部变更，只有本批每一行的定位及替换条件仍有效时才写入会话。"""
    if not selected or len(selected) > MAX_LINES or len(review.lines) + len(selected) > MAX_TOTAL_BOXES:
        raise ValueError("请选择可加入的行，并检查定位数量上限。")
    first = selected[0].selection
    if not first:
        raise ValueError("请选择有效候选。")
    used = Occupied(review, rows, first.page)
    staged = replace(review, lines=dict(review.lines))
    pending = list(rows)
    keys = []
    previous = []
    for item in selected:
        selection = item.selection
        if not selection or selection.page != first.page or len(selection.records) != 1:
            raise ValueError("表格候选不在同一页或缺少明细。")
        hits = used.check(selection.rect)
        if (
            (item.replace is None and hits)
            or (item.replace is not None and (len(hits) != 1 or hits[0] is not item.replace))
            or any(_matching(selection.rect, r) for r in previous)
        ):
            raise ValueError("有行与现有明细重叠或已被修改，请重新选择。")
        key = adopt(staged, pending, selection, replace=item.replace)
        staged.lines[key]["类型"] = "框选表格"
        keys.append(key)
        previous.append(selection.rect)

    def order(row):
        line = staged.lines[row["图框ID"]]
        return line["页码"], line["上"] + line["下"], line["左"]

    # 框选的表格可能位于早先已识别的散排公式上方，应还原纸面顺序。
    pending.sort(key=order)
    review.lines.update((key, staged.lines[key]) for key in keys)
    rows[:] = pending
    return keys
