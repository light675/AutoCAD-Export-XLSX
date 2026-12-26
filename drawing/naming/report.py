# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可脱离桌面软件传阅的补名复核清单。与原表分开，不写外部链接或公式。"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook

import workbook_style as style
from drawing.files import publish_copy

from .review import compare
from .suggest import Plan, context_text
from .types import Suggestion, checked_name

SUMMARY = (
    "原表位置",
    "编号",
    "尺寸 / mm",
    "数量",
    "复核状态",
    "采纳名称",
    "本地建议",
    "AI 建议",
    "其他可能或未采纳的手填值",
    "依据",
)
WIDTHS = (21, 14, 25, 9, 14, 19, 18, 18, 25, 16)
TRACE = ("原表位置", "图框句柄", "本地依据", "AI 说明", "原文、备注与图层", "关联位置")
TRACE_WIDTHS = (21, 15, 48, 30, 49, 21)


def _line(ws, i, values, widths, state):
    height = 28
    for c, (v, w) in enumerate(zip(values, widths, strict=True), 1):
        bg = style.MIST if i % 2 == 0 else style.PAPER
        color = style.TEXT
        bold = False
        if ws.title == "补名复核":
            if c in (5, 6) and state == "已采纳":
                bg, color, bold = style.MINT, style.TEAL, True
            elif c == 5:
                bg, color = (style.ERROR, style.RED) if state == "有分歧" else (style.WARN, style.AMBER)
            elif c == 8 and v:
                bg, color = style.INPUT, style.BLUE
        if isinstance(v, str) and len(v) > 400:
            v = v[:396] + "…"
        style.put(
            ws,
            i,
            c,
            v,
            bg=bg,
            color=color,
            bold=bold,
            align="center" if w < 26 else "left",
            wrap=True,
            bottom=style.RULE,
        )
        if v:
            height = max(height, style.height_for(v, w - 1))
    ws.row_dimensions[i].height = min(height, 260)


def _build(plan, approved, ai, manual):
    book = Workbook()
    book.properties.creator = "图纸出表"
    sheet = book.active
    sheet.title = "补名复核"
    trace = book.create_sheet("依据明细")
    targets = plan.source.missing
    n = len(targets)
    accepted = len(approved)
    style.table_header(
        sheet,
        "部件名称  /  复核清单",
        f"已采纳 {accepted} 条    ·    待复核 {n - accepted} 条    ·    本表只记录本次选择。按原表位置查阅「依据明细」，请先核实图框是否来自同一原图。",
        SUMMARY,
        WIDTHS,
        freeze=2,
        count=n,
    )
    src = plan.source
    details = f"原表 {src.path.name}    ·    SHA-256 前 12 位 {src.digest[:12]}"
    if src.reference:
        details += f"    ·    参考 {src.reference.name}    ·    {src.reference_digest[:12]}"
    style.table_header(trace, "名称的来源与判断依据", details, TRACE, TRACE_WIDTHS, freeze=1, count=n)
    for i, row in enumerate(targets, style.HEAD_ROW + 1):
        key = row.key
        evidence = compare(plan, key, ai.get(key), manual.get(key, ""))
        local, model = evidence.local, evidence.model
        state = evidence.state(key in approved)
        location = f"{row.sheet} · {row.row}"
        other = list(plan.alternatives.get(key, ()))
        if manual.get(key) and manual[key] != approved.get(key):
            other.append(manual[key])
        _line(
            sheet,
            i,
            (
                location,
                row.code,
                row.size_text,
                row.quantity,
                state,
                approved.get(key),
                local.name if local else "",
                model.name if model else "",
                "、".join(dict.fromkeys(other)),
                local.method if local else model.method if model else "—",
            ),
            WIDTHS,
            state,
        )
        related = "、".join(f"{name} · {r}" for name, r, _ in row.linked)
        _line(
            trace,
            i,
            (
                location,
                row.frame_handle,
                local.reason if local else "需人工辨别" if other else "缺少唯一证据",
                model.reason if model else "",
                context_text(row),
                related,
            ),
            TRACE_WIDTHS,
            state,
        )
    return book


def write_review(
    plan: Plan,
    target: Path,
    approved: dict[str, str] | None = None,
    ai: dict[str, Suggestion] | None = None,
    manual: dict[str, str] | None = None,
) -> Path:
    """输出所有缺名行，包括缺少依据和仍未采纳的记录，按源表顺序排列。"""
    target = Path(target)
    if target.suffix.casefold() != ".xlsx":
        raise ValueError("复核清单请另存为 XLSX。")
    keys = {row.key for row in plan.source.missing}
    ai = ai or {}
    approved = {k: checked_name(v) for k, v in (approved or {}).items()}
    manual = {k: checked_name(v) for k, v in (manual or {}).items()}
    if (
        not keys
        or not (ai.keys() | approved.keys() | manual.keys()) <= keys
        or any(k != v.key for k, v in ai.items())
    ):
        raise ValueError("没有可补名行，或复核记录与原表不符。")

    def writer(path):
        plan.source.check_current()
        book = _build(plan, approved, ai, manual)
        try:
            book.save(path)
        finally:
            book.close()
        saved = load_workbook(path, read_only=True)
        try:
            if any(tab.max_row != len(keys) + style.HEAD_ROW for tab in saved):
                raise ValueError("复核清单行数不符。")
            values = saved["补名复核"].iter_rows(
                min_row=style.HEAD_ROW + 1, min_col=6, max_col=6, values_only=True
            )
            for row, (value,) in zip(plan.source.missing, values, strict=True):
                if value != approved.get(row.key):
                    raise ValueError("采纳的名称与清单不符。")
        finally:
            saved.close()
        plan.source.check_current()

    return publish_copy(target, writer)
