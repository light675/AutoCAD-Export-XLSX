# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把同号的不同图框或无编号的成套板件放在一起复核，默认不参与计价。"""

from __future__ import annotations

from collections import defaultdict

from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Font

from cutlist_parser import code_key, numeric_text
from quote_data import ACTIONS, date_value
from workbook_style import (
    AMBER,
    AREA,
    BLUE,
    COUNT,
    ERROR,
    HEAD_ROW,
    INK,
    INPUT,
    MINT,
    MIST,
    PAPER,
    RED,
    RULE,
    TEAL,
    TEXT,
    WARN,
    fill,
    height_for,
    link,
    numeric_format,
    put,
    span,
    table_header,
    validate,
)

REVIEW = "分组复核"


def collect_groups(lines, start):
    """同组含复尺、缺数量等其他问题时仍须逐行核对，不能用整组操作覆盖。"""
    by_frame = defaultdict(list)
    for r, line in enumerate(lines, start):
        if line.frame:
            by_frame[
                line.source.get("客户姓名", ""),
                code_key(line.code),
                line.frame,
                date_value(line.source.get("下单日期")),
            ].append((r, line))
    comparisons = defaultdict(list)
    for (client, code, frame, day), entries in by_frame.items():
        expected = f"版本冲突 {frame}" if code else "无编号"
        if not all(line.action == "待核" and line.reason == expected for _, line in entries):
            continue
        if code:
            key = (client, "同号多版", (code, day))
        else:
            # 按多重集比较。两块相同的板不能与一块板视为完全相同。
            key = (
                client,
                "未编号",
                tuple(
                    sorted(
                        (
                            line.name,
                            *line.size,
                            line.pieces,
                            line.unit,
                            line.source.get("数量来源", ""),
                            line.source.get("备注/工艺", ""),
                            line.source.get("产品名称/总要求", ""),
                        )
                        for _, line in entries
                    )
                ),
            )
        comparisons[key].append(entries)
    groups = []
    for (_, reason, _), candidates in comparisons.items():
        if reason == "同号多版" and len(candidates) < 2:
            continue
        if reason == "未编号" and len(candidates) > 1:
            reason = "明细相同"
        groups.append((reason, candidates))
    return groups


def review_formula(group, end):
    # 通过固定组号查找，按编号、日期、图框排序后不改变关联。重复或缺失的组号一律待核。
    keys = f"'{REVIEW}'!$A$5:$A${end}"
    values = f"'{REVIEW}'!$K$5:$K${end}"
    return (
        f'=IFERROR(IF(COUNTIF({keys},"{group}")=1,INDEX({values},MATCH("{group}",{keys},0)),"待核"),"待核")'
    )


def group_choice(r, end):
    """生成与对外报价复核共用的整组处理表达式。"""
    return (
        f'=IF(J{r}="排除","排除",IF(AND(J{r}="计入",B{r}<>"",'
        f'COUNTIFS($B$5:$B${end},B{r},$J$5:$J${end},"计入")=1),"计入","待核"))'
    )


def describe(entries):
    parts = []
    for _, line in entries[:2]:
        size = "×".join(numeric_text(length) for length in line.size)
        parts.append(f"{line.name}  {size}  {numeric_text(line.pieces)} 件")
    if len(entries) > 2:
        parts.append(f"另有 {len(entries) - 2} 行，点击报价行查看")
    return "\n".join(parts)


def write_review(wb, lines, start, quote_title):
    """返回报价行到处理公式的映射。无可分组记录时不增加空页。"""
    groups = collect_groups(lines, start)
    count = sum(len(candidates) for _, candidates in groups)
    if not count:
        return {}
    ws = wb.create_sheet(REVIEW)
    ws.sheet_view.zoomScale = 85
    ws.sheet_properties.tabColor = "D69B4A"
    widths = [11, 11, 15, 16, 14, 16, 44, 9, 14, 13, 13, 12]
    header = [
        "组号",
        "对照号",
        "复核原因",
        "部件编号",
        "图框 ID",
        "下单日期",
        "部件与尺寸（mm）",
        "行数",
        "原始面积\n（㎡）",
        "整组处理",
        "组内默认",
        "报价行",
    ]
    table_header(
        ws,
        "分组复核",
        "仅列出只需核对编号或版本的组。点击右侧报价行检查原文，在蓝色列选择处理方式。报价页 M 列手动修改优先。",
        header,
        widths,
        freeze=2,
        count=count,
    )
    ws.row_dimensions[3].height = 26
    span(
        ws,
        3,
        1,
        10,
        "同一对照号最多选一组计入。多选时这些组保持待核。明细相同的图框可能对应不同位置，请回图确认。",
        wrap=True,
        bg=WARN,
        color=AMBER,
        indent=1,
    )
    link(span(ws, 3, 11, 12, "返回报价", align="center", bg=MINT), quote_title, "A1")
    ws.cell(4, 10).fill = fill(BLUE)
    end = HEAD_ROW + count
    actions = {}
    r = HEAD_ROW
    for index, (reason, candidates) in enumerate(groups, 1):
        group_set = f"P{index:03d}"
        base = MIST if index % 2 else PAPER
        for j, entries in enumerate(candidates):
            r += 1
            group_id = f"R{r - HEAD_ROW:03d}"
            origin, first = entries[0]
            sample = describe(entries)
            ws.row_dimensions[r].height = max(
                32,
                height_for(sample, widths[6]),
                height_for(first.code, widths[3]),
                height_for(first.frame, widths[4]),
            )
            area = sum(
                line.size[0] * line.size[1] * line.pieces / 1_000_000
                for _, line in entries
                if line.unit == "平方"
            )
            # J 列保留用户选择。K 列只在同一对照组内未选中多个版本时才允许计入。
            active = group_choice(r, end)
            for c, value in enumerate(
                (
                    group_id,
                    group_set,
                    reason,
                    first.code or "—",
                    first.frame,
                    date_value(first.source.get("下单日期")),
                    sample,
                    len(entries),
                    area,
                    "待核",
                    active,
                    origin,
                ),
                1,
            ):
                cell = put(
                    ws,
                    r,
                    c,
                    value,
                    formula=(c == 11),
                    bg=INPUT if c == 10 else base,
                    color=BLUE if c == 10 else INK if c in (2, 4, 11) else TEXT,
                    align="left" if c == 7 else "right" if c in (8, 9) else "center",
                    bold=c in (2, 10),
                    wrap=c in (3, 4, 5, 7),
                    fmt=AREA if c == 9 else COUNT if c == 8 else numeric_format(value),
                    top=RULE if j == 0 else None,
                )
                if c == 12:
                    link(cell, quote_title, f"M{origin}")
            formula = review_formula(group_id, end)
            for quote_row, _ in entries:
                actions[quote_row] = formula
    validate(ws, [f"J5:J{end}"], options=ACTIONS)
    for area, condition, bg, color in [
        (f"J5:K{end}", "$J5<>$K5", ERROR, RED),
        (f"K5:K{end}", '$K5="计入"', MINT, TEAL),
        (f"C5:C{end}", '$C5="明细相同"', WARN, AMBER),
    ]:
        ws.conditional_formatting.add(
            area, FormulaRule(formula=[condition], fill=fill(bg), font=Font(color=color, bold=True))
        )
    return actions
