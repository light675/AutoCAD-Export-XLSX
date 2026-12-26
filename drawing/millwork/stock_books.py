# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""按材料批次、原板和单件分层列出试排结果，待核件单独保留。"""

from __future__ import annotations

from collections import Counter, defaultdict

import workbook_style as style

from .books import _book, _mark, _table
from .plan import fmt
from .stock import SCALE, Trial


def number(index):
    return f"S{index:03d}"


def size(slot):
    return f"{fmt(slot.w / SCALE)} × {fmt(slot.h / SCALE)}" if slot else "—"


def batches(trial):
    pages = defaultdict(list)
    for n, s in enumerate(trial.sheets, 1):
        pages[s.batch].append((n, s))
    pending = Counter(i.blank.batch for i in trial.held)
    for material, thickness in sorted(set(pages) | pending.keys()):
        group = material, thickness
        entries = pages[group]
        count = len(entries)
        area = sum(s.used for _, s in entries)
        yield (
            material,
            thickness,
            count,
            sum(len(s.placements) for _, s in entries),
            round(area / (SCALE**2 * 1e6), 4),
            f"{area / (count * trial.area):.1%}" if count else "—",
            pending[group],
            number(entries[0][0]) if count else "—",
        )


def _details(trial):
    for n, sheet in enumerate(trial.sheets, 1):
        for p in sheet.placements:
            item = p.blank.item
            b = p.box
            yield (
                number(n),
                p.blank.label,
                item.owner,
                item.measure.name,
                item.material,
                item.measure.thickness,
                b.x / SCALE,
                b.y / SCALE,
                b.w / SCALE,
                b.h / SCALE,
                item.grain,
                "转 90°" if p.rotated else "原向",
            )


def _pending(trial):
    for held in trial.held:
        item = held.blank.item
        yield (
            held.blank.label,
            item.owner,
            item.measure.name,
            item.material,
            *item.measure.size,
            item.grain,
            held.reason,
        )


def write_book(trial: Trial, path):
    trial.verify()
    wb = _book()
    summary = _table(
        wb,
        "材料试算",
        "材料试算    /    仅统计已排入的板件",
        f"{trial.caption}。原板 {len(trial.sheets)} 张，排入 {trial.placed} 件，待核 {len(trial.held)} 件。占用率按成品投影面积除以整板面积计算。",
        ("材质", "厚度 mm", "试排张数", "排入件数", "面积 ㎡", "占用率", "待核件数", "首张原板"),
        (29, 13, 14, 14, 16, 13, 15, 16),
        list(batches(trial)),
    )
    style.span(
        summary,
        3,
        1,
        8,
        trial.assumptions + "。不含封边余量与花纹对缝。试算不能直接用于生产或采购。",
        bg=style.WARN,
        color=style.AMBER,
        wrap=True,
        indent=1,
    )
    summary.row_dimensions[3].height = 39
    if trial.held:
        pending = _table(
            wb,
            "暂未排入",
            "暂未排入    /    需复核",
            "不对超限件自动拼接、缩尺或换料。所有未排件都未进入试排张数。长宽厚单位为 mm。",
            ("板号-序号", "构件", "名称", "材质", "长", "宽", "厚", "纹理", "未排原因"),
            (16, 13, 17, 23, 11, 11, 10, 12, 47),
            list(_pending(trial)),
        )
        pending.sheet_properties.tabColor = style.AMBER
        first = {}
        for r, p in enumerate(trial.held, 5):
            first.setdefault(p.blank.batch, r)
        for r, row in enumerate(batches(trial), 5):
            if row[6]:
                style.link(summary.cell(r, 7), pending.title, "A" + str(first[row[:2]]))

    if trial.sheets:
        offset = page_offset(trial)
        groups = _table(
            wb,
            "原板索引",
            "原板索引    /    点击原板号查看板件",
            f"{trial.caption}。最大余料仅指当前拆分产生的单一矩形。未对余料计价。",
            ("原板号", "材质", "厚度 mm", "件数", "投影面积 ㎡", "占用率", "最大余料 mm", "试排图页码"),
            (14, 28, 13, 11, 18, 13, 27, 16),
            [
                (
                    number(n),
                    s.batch[0],
                    s.batch[1],
                    len(s.placements),
                    round(s.used / (SCALE**2 * 1e6), 4),
                    f"{s.used / trial.area:.1%}",
                    size(s.largest),
                    offset + n,
                )
                for n, s in enumerate(trial.sheets, 1)
            ],
        )
        detail = _table(
            wb,
            "板件位置",
            "板件位置    /    原板左下角为原点",
            "X 沿原板标称长度，Y 沿标称宽度，坐标已包含修边。占长与占宽按实际摆放方向。单位 mm。同号序号仅用于本次试排。",
            ("原板", "板号-序号", "构件", "名称", "材质", "厚", "X", "Y", "占长", "占宽", "纹理", "放置"),
            (12, 16, 13, 16, 22, 9, 12, 12, 12, 12, 12, 13),
            list(_details(trial)),
        )
        by_id = {}
        pos = 5
        for n, p in enumerate(trial.sheets, 1):
            by_id[number(n)] = n + 4
            style.link(groups.cell(n + 4, 1), detail.title, f"B{pos}")
            for r in range(pos, pos + len(p.placements)):
                style.link(detail.cell(r, 1), groups.title, f"A{n + 4}")
            pos += len(p.placements)
        for r, row in enumerate(batches(trial), 5):
            if row[-1] in by_id:
                style.link(summary.cell(r, 8), groups.title, f"A{by_id[row[-1]]}")
    _mark(wb, path)
    wb.close()


COVER_ROWS = 11


def page_offset(trial):
    from math import ceil

    batch_count = len({s.batch for s in trial.sheets} | {h.blank.batch for h in trial.held})
    return max(1, ceil(batch_count / COVER_ROWS)) + ceil(len(trial.held) / COVER_ROWS)
