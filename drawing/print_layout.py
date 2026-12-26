# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""报价页自动分页。保留重复表头，按实际行高预留总计、费用及条款的位置。"""

from __future__ import annotations

from openpyxl.worksheet.pagebreak import Break

# 本模板 14 列横向 A4。短表可适度缩放；长表为字体和边距差异留白。
SHORT_MAX = 850
LONG_TARGET = 608


def partition(heights, first, later, closing):
    """返回每页的结束行（不包含该行）。从末页预留费用区，再平衡相邻页留白。"""
    n = len(heights)
    total = sum(heights)
    if n <= 1 or total + closing <= first:
        return [n]
    # 由后向前尽量装满，得到每个分隔点最早可出现的行号。
    tail = []
    end = n
    remaining = total
    while end > 1 and (not tail or remaining > first):
        available = later - (closing if not tail else 0)
        cursor = end
        while cursor > 1 and (cursor == end or heights[cursor - 1] <= available):
            cursor -= 1
            available -= heights[cursor]
            remaining -= heights[cursor]
        tail.append(cursor)
        end = cursor
    # 末页和其他页都能放下的前提下，把多余空间按页均分。
    cuts = []
    start = 0
    room = first + later * len(tail)
    required = total + closing
    for i, earliest in enumerate(reversed(tail)):
        cap = first if not i else later
        count = len(tail) - i + 1
        target = cap - max(0, room - required) / count
        max_cut = n - count + 1
        pos = start
        used = 0
        while pos < max_cut:
            following = used + heights[pos]
            if pos > start and (
                following > cap or (pos >= earliest and abs(used - target) <= abs(following - target))
            ):
                break
            pos += 1
            used = following
        cuts.append(pos)
        start = pos
        required -= used
        room -= cap
    return [*cuts, n]


def plan_pages(heading, repeat, heights, closing):
    if heading + sum(heights) + closing <= SHORT_MAX:
        return []
    return partition(heights, LONG_TARGET - heading, LONG_TARGET - repeat, closing)[:-1]


def paginate(ws, first, last):
    heights = [ws.row_dimensions[i].height or 15 for i in range(1, ws.max_row + 1)]
    heading = sum(heights[: first - 1])
    repeat = sum(heights[first - 3 : first - 1])
    data = heights[first - 1 : last]
    closing = sum(heights[last:])
    if sum(heights) <= SHORT_MAX:
        ws.page_setup.fitToHeight = 1
        return
    for count in plan_pages(heading, repeat, data, closing):
        ws.row_breaks.append(Break(id=first + count - 1))
