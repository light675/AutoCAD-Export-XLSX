# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""跨行编号必须有同组小计、连续序号、居中编号及明确分隔线，始终作为待核候选。"""

from __future__ import annotations

import re
from bisect import bisect_left
from statistics import median

from cutlist_parser import normalize_text
from quote_data import number

from .header import compact
from .rows import Reading


def _columns(entry):
    """仅处理明确标出编号小计的报价，不把无编号的普通表格当作合并单元格。"""
    labels = ("序号", "部件编号", "部件名称", "件数", "计费量", "编号小计")
    centers = {}
    for word in entry.words:
        key = compact(word)
        if key in labels:
            if key in centers:
                return None
            centers[key] = word.cx
    if not all(key in centers for key in labels):
        return None
    ordered = [centers[key] for key in labels]
    if any(b <= a for a, b in zip(ordered, ordered[1:])):
        return None
    subtotal = centers["编号小计"]
    neighbors = [abs(subtotal - w.cx) for w in entry.words if abs(subtotal - w.cx) > w.height * 0.8]
    if not neighbors:
        return None
    return (*ordered[:3], subtotal, min(neighbors) * 0.49)


def _supplement(lines, top, bottom, columns):
    serial, code, name, subtotal, radius = columns
    index_radius = (code - serial) * 0.42
    code_radius = min(code - serial, name - code) * 0.45
    rows = []
    codes = []
    sums = []
    for pos, entry in lines:
        for word in entry.words:
            if not top < word.cy < bottom:
                continue
            if abs(word.cx - code) < code_radius:
                codes.append((pos, word))
            elif abs(word.cx - subtotal) < radius:
                sums.append((pos, word))
            elif abs(word.cx - serial) < index_radius:
                value = normalize_text(word.text).strip()
                if not re.fullmatch(r"[1-9]\d{0,5}", value) or entry.kind != "表格" or len(entry.rows) != 1:
                    return
                rows.append((word.cy, int(value), entry))
    if len(codes) != 1 or len(sums) != 1 or not 2 <= len(rows) <= 36:
        return
    origin, tag = codes[0]
    sum_origin, total = sums[0]
    label = normalize_text(tag.text).strip()
    if (
        not re.fullmatch(r"(?=.*\d)[A-Za-z0-9][-A-Za-z0-9_.]{1,23}号?", label)
        or tag.score < 0.90
        or number(total.text) is None
    ):
        return
    rows.sort(key=lambda row: row[0])
    step = median(row[0] - prior[0] for prior, row in zip(rows, rows[1:]))
    if step <= 0 or any(
        not 0.7 * step <= current[0] - prior[0] <= 1.3 * step or current[1] != prior[1] + 1
        for prior, current in zip(rows, rows[1:])
    ):
        return
    center = (rows[0][0] + rows[-1][0]) / 2
    if (
        max(abs(tag.cy - center), abs(total.cy - center)) > 0.28 * step
        or not 0.2 * step <= rows[0][0] - top <= 1.05 * step
        or not 0.2 * step <= bottom - rows[-1][0] <= 1.05 * step
        or any(entry.rows[0].get("部件编号") not in ("", None, label) for _, _, entry in rows)
    ):
        return
    for _, _, entry in rows:
        record = entry.rows[0]
        if not record.get("部件编号") and not entry.context:
            record["部件编号"] = label
            entry.context = tuple(sorted({origin, sum_origin}))
            entry.inferred = "合并编号"


def link_group_codes(entries: list[Reading], dividers) -> None:
    if not dividers:
        return
    headers = [e for e in entries if e.kind == "表头"]
    if len(headers) > 70:
        return
    for header in headers:
        columns = _columns(header)
        if not columns:
            continue
        left, _, _, right, _ = columns
        top = header.bounds[3]
        stop = min(
            (
                e.bounds[1]
                for e in headers
                if e.bounds[1] > top and e.bounds[0] < right and e.bounds[2] > left
            ),
            default=float("inf"),
        )
        borders = sorted({y for x, y, end in dividers if top < y < stop and x < left and end > right})
        if not borders:
            continue
        groups = [[] for _ in borders]
        for i, line in enumerate(entries, 1):
            if line is header:
                continue
            x1, y1, x2, y2 = line.bounds
            if x1 > right + columns[-1] or x2 < left or y2 < top or y1 > borders[-1]:
                continue
            n = bisect_left(borders, (y1 + y2) / 2)
            if n < len(borders):
                groups[n].append((i, line))
        for group, lower in zip(groups, borders):
            if group:
                _supplement(group, top, lower, columns)
            top = lower
