# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从重复或错开排列的独立表头推断分栏，不依赖固定页宽和列数。"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from functools import cache
from statistics import median

from drawing.columns import DIMS, dimension_header, identify

from .types import Word


@dataclass(frozen=True)
class Span:
    left: float
    right: float
    y: float
    height: float


def _partition(keys: list[str], row: list[Word]):
    """两个字段重复不等于有两张表。只有每段都能独立作为有效表头才分栏。"""
    if len(keys) > 100:
        return ()
    h = max(1, median(w.height for w in row))

    @cache
    def solve(start):
        if start == len(keys):
            return 0, ()
        choices = []
        seen = set()
        for end in range(start + 1, len(keys) + 1):
            key = keys[end - 1]
            if key in seen:
                break
            seen.add(key)
            if not dimension_header(seen):
                continue
            tail = solve(end)
            if tail is None:
                continue
            # 优先少切列、相同的起始字段和较宽的栏间距。
            gap = (row[start].x1 - row[start - 1].x2) / h if start else 0
            score = tail[0] - 20 + 5 * int(keys[start] == keys[0]) + min(max(0, gap), 8)
            choices.append((score, ((start, end), *tail[1])))
        return max(choices) if choices else None

    result = solve(0)
    return result[1] if result else ()


def headers(rows):
    spans = []
    for row in rows:
        recognized = [(w, f.key) for w in row if (f := identify(w.text))]
        if not recognized:
            continue
        words, keys = zip(*recognized)
        if not dimension_header(keys):
            continue
        if len(keys) == len(set(keys)):
            groups = [(0, len(keys))]
        elif sum(key in (DIMS[0], "规格") for key in keys) >= 2:
            groups = _partition(keys, words)
        else:
            continue
        for start, end in groups:
            part = words[start:end]
            spans.append(
                Span(part[0].cx, part[-1].cx, median(w.cy for w in part), median(w.height for w in part))
            )
    return sorted(spans, key=lambda s: s.y)


def sections(rows):
    """只在相邻的完整表头之间分栏。遇到跨栏的新表头则重新定义该页下半段。"""
    titles = headers(rows)
    if len(titles) < 2 or len(titles) > 250:
        return [rows]
    cuts = []
    for i, title in enumerate(titles):
        nearby = []
        for other in titles[i + 1 :]:
            if other.y - title.y > title.height * 7:
                break
            if other.left > title.right:
                nearby.append((title.right, other.left))
            elif title.left > other.right:
                nearby.append((other.right, title.left))
        for left, right in nearby:
            if right - left < title.height:
                continue
            # 对三栏及以上，仅在两个直接相邻的表头之间切分。
            if any(
                s.left < right and s.right > left and abs(s.y - title.y) < title.height * 7 for s in titles
            ):
                continue
            cut = (left + right) / 2
            stop = next(
                (s.y - s.height / 2 for s in titles if s.y > title.y and s.left < cut < s.right), float("inf")
            )
            cuts.append((title.y - title.height / 2, stop, cut))
    if not cuts:
        return [rows]

    groups = []
    previous = None
    for row in rows:
        y = median(w.cy for w in row)
        separators = sorted({x for start, stop, x in cuts if start <= y < stop})
        if separators != previous:
            current = [[] for _ in range(len(separators) + 1)]
            groups.extend(current)
            previous = separators
        parts = {}
        for word in row:
            parts.setdefault(bisect_left(separators, word.cx), []).append(word)
        for position, cells in parts.items():
            current[position].append(cells)
    return [group for group in groups if group]
