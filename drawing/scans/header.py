# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""处理分层表头、计费量列和宽名称列。始终保留原始文字框用于回查。"""

from __future__ import annotations

import re
from statistics import median

from cutlist_parser import normalize_text
from drawing.columns import DIMS, Field, dimension_header, identify

from .types import Word


def compact(word: Word):
    return "".join(normalize_text(word.text).lower().split())


def _field(word):
    return identify(word.text) or Field("")


def _quote_fields(row):
    items = [(w, _field(w)) for w in sorted(row, key=lambda w: w.cx)]
    labels = [compact(w) for w, _ in items]
    # 白字反色表头常有断笔。必须同时匹配顺序、计费量、单位、金额才做局部纠正。
    if (
        len(labels) >= 8
        and labels[0] == "序号"
        and labels[5] == "计费量"
        and labels[6].startswith("单位")
        and any(t.startswith("金额") for t in labels[7:])
    ):
        assumptions = (
            (1, r"编[二号]", Field("部件编号")),
            (2, r"产品/项[目日]?", Field("部件名称")),
            (3, r"[现规]?格\(?mm\)?", Field("规格", "mm")),
            (4, r"[牛件]数", Field("数量")),
        )
        if all(
            items[i][1].key == value.key or re.fullmatch(pattern, labels[i])
            for i, pattern, value in assumptions
        ):
            for i, _, value in assumptions:
                w, f = items[i]
                if not f.key:
                    items[i] = w, value
    if labels.count("件数") == 1 and any(t in labels for t in ("计费量", "单位", "计量单位")):
        items = [(w, Field("") if f.key == "数量" and compact(w) == "数量" else f) for w, f in items]
    return items


def header_warning(row):
    names = [w.text for w, f in _quote_fields(row) if f.key and not _field(w).key]
    return "按相邻列推断表头，请核对 " + "、".join(names) if names else ""


def boundaries(row):
    items = _quote_fields(row)
    axes = [w for w, f in items if f.key in DIMS]
    parent = None
    if len(axes) >= 2:
        lo, hi = min(w.cx for w in axes), max(w.cx for w in axes)
        mid = median(w.cy for w in axes)
        parent = next(((w, f) for w, f in items if f.key == "规格" and lo <= w.cx <= hi and w.cy < mid), None)
    result = []
    for w, f in items:
        if parent and (w, f) == parent:
            continue
        if parent and compact(w) in {"(元)", "元", "(mm)", "(毫米)"}:
            continue
        if parent and f.key in DIMS and not f.unit and parent[1].unit:
            f = Field(f.key, parent[1].unit)
        # 未知的列仍然占位，避免计费面积、金额或序号落入尺寸和件数列。
        result.append((w.cx, f))
    keys = [f.key for _, f in result if f.key]
    if not dimension_header(keys) or len(keys) != len(set(keys)):
        return None
    return result


def _candidate(row):
    # 只有同一片表头带才允许合并。遇到数值行或单独标题立即停止。
    if len(row) > 80 or any(re.search(r"\d", v.text) for v in row):
        return False
    return any(_field(w).key or compact(w) in {"序号", "计费量", "(元)", "金额", "编号小计"} for w in row)


def combine_headers(rows):
    """多行表头先纵向合并，共享其上方的规格单位。金额本身不进入候选。"""
    result = []
    for row in rows:
        if not result or not 2 <= len(row) <= 60:
            result.append(row)
            continue
        axes = [w for w in row if _field(w).key in DIMS]
        if len(axes) < 2 or not _candidate(row):
            result.append(row)
            continue
        mid = median(w.cy for w in axes)
        h = max(1, median(w.height for w in axes))
        combined = list(row)
        used = 0
        for previous in result[-5:][::-1]:
            if mid - median(w.cy for w in previous) > 1.85 * h or not _candidate(previous):
                break
            fields = [_field(w).key for w in previous]
            if any(k in DIMS for k in fields):
                break
            combined.extend(previous)
            used += 1
        if (
            used
            and any(_field(w).key in {"部件名称", "部件编号", "数量"} for w in combined)
            and boundaries(combined)
        ):
            del result[-used:]
            row = sorted(combined, key=lambda w: w.cx)
        result.append(row)
    return result


def column_index(word, columns, header):
    """名称列常比编号列宽且内容左对齐，中文名称开头可能比表头中点更偏左。"""
    i = min(range(len(columns)), key=lambda j: abs(columns[j] - word.cx))
    if i + 1 < len(columns) and header[i][1].key == "部件编号" and header[i + 1][1].key == "部件名称":
        gap = columns[i + 1] - columns[i]
        if (
            gap > 0
            and word.cx >= columns[i] + 0.32 * gap
            and word.x1 > columns[i] + 0.14 * gap
            and re.search(r"[\u3400-\u9fff]", word.text)
        ):
            return i + 1
    return i
