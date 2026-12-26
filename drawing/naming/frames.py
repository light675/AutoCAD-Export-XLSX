# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用图框句柄约束加工轮廓与拆单表的匹配。句柄只在一份图纸内有意义。"""

from __future__ import annotations

import re
from collections import defaultdict
from itertools import product

from .types import Item

# 不改变表内尺寸。只允许两条轮廓边在出现小数舍入差时给出弱提示。
EDGE_TOLERANCE = 0.2


def normalize_handle(row):
    text = row.frame_handle.upper()
    if not re.fullmatch(r"[0-9A-F]{1,16}", text):
        return ""
    return text.lstrip("0")


def _compatible(row, known):
    for a, b in ((row.layout, known.layout), (row.title, known.title), (row.clean_code, known.clean_code)):
        if a and b and a.casefold() != b.casefold():
            return False
    return True


class Frames:
    def __init__(self):
        self._cells = defaultdict(list)

    def add(self, row: Item, name: str):
        dims = row.dimensions
        handle = normalize_handle(row)
        if dims and handle and name:
            self._cells[handle, int(dims[0]), int(dims[1])].append((row, name))

    def matches(self, row: Item) -> dict[str, tuple[float, Item]]:
        dims = row.dimensions
        handle = normalize_handle(row)
        if not dims or not handle:
            return {}
        names = {}
        x, y = sorted(row.sizes[:2], reverse=True)
        for dx, dy in product((-1, 0, 1), repeat=2):
            bucket = self._cells.get((handle, int(dims[0]) + dx, int(dims[1]) + dy), ())
            if len(bucket) > 500:
                return {}
            for known, name in bucket:
                if not _compatible(row, known):
                    continue
                t = known.sizes[2]
                if t and row.sizes[2] and abs(t - row.sizes[2]) > 0.0100001:
                    continue
                u, v = sorted(known.sizes[:2], reverse=True)
                delta = round(max(abs(x - u), abs(y - v)), 6)
                if delta <= EDGE_TOLERANCE and (name not in names or delta < names[name][0]):
                    names[name] = (delta, known)
        return names
