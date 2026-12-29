# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""项目概览工作表与原核查入口。出表业务统一使用 drawing.conversion。"""

from __future__ import annotations

from drawing.conversion.checks import LEVELS, check_tables, drawing_clients, price_snapshot, statistics
from drawing.conversion.workbook import PREVIEW_LIMIT, make_result
from workbook_style import (
    AMBER,
    COUNT,
    GOLD,
    INK,
    MINT,
    MIST,
    MUTED,
    PAPER,
    RED,
    RULE,
    TEAL,
    TEXT,
    height_for,
    link,
    setup,
    span,
    widths,
)

__all__ = [
    "LEVELS",
    "PREVIEW_LIMIT",
    "check_tables",
    "drawing_clients",
    "make_result",
    "price_snapshot",
    "statistics",
    "write_project_sheet",
]


def write_project_sheet(wb, project, source, tables, lines):
    """项目资料和导出时的核查快照在普通清单与报价模式下都可用。"""
    ws = wb.create_sheet("项目与核查概览")
    ws.sheet_properties.tabColor = TEAL
    widths(ws, [16, 18, 16, 18, 16, 18, 16, 18])
    clients = drawing_clients(tables.latest)
    counts = statistics(tables, lines)
    ws.row_dimensions[1].height = 38
    title = project.project or source.stem
    show_logo = bool(project.logo and not lines)
    if show_logo:
        from csv_to_quote_xlsx import prepare_logo

        span(ws, 1, 1, 2, "")
        ws.add_image(prepare_logo(project.logo, width=232, height=72), "A1")
    span(ws, 1, 3 if show_logo else 1, 6, title, bg=INK, color=PAPER, bold=True, size=16, indent=1, wrap=True)
    ws.row_dimensions[1].height = height_for(title, 38 if show_logo else 60, minimum=55 if show_logo else 38)
    span(ws, 1, 7, 8, "项目与核查概览", bg=TEAL, color=PAPER, bold=True, align="center")
    ws.row_dimensions[2].height = height_for(source.name, 108, minimum=24)
    span(ws, 2, 1, 8, f"来源文件  {source.name}", color=MUTED, indent=1, bottom=GOLD, wrap=True)
    contact = "  ".join(filter(None, (project.contact, project.company_phone)))
    customer = project.customer or ("、".join(clients) if clients else "")
    for r, fields in enumerate(
        [
            ("客户名称", customer, "供货方", project.company),
            ("联系电话", project.customer_phone, "业务联系", contact),
            ("安装地址", project.address, "公司地址", project.company_address),
        ],
        4,
    ):
        ws.row_dimensions[r].height = max(height_for(text, 47, minimum=28) for text in fields)
        for c in (1, 5):
            label, value = fields[:2] if c == 1 else fields[2:]
            span(ws, r, c, c, label, bg=MIST, color=INK, align="center", bold=True, bottom=RULE)
            span(ws, r, c + 1, c + 3, value or "—", wrap=True, indent=1, bottom=RULE)
    for r, label, content in [(7, "源文件客户", "、".join(clients)), (8, "项目备注", project.note)]:
        ws.row_dimensions[r].height = height_for(content, 110, minimum=25)
        span(ws, r, 1, 1, label, bg=MIST, color=INK, bold=True, align="center", bottom=RULE)
        span(ws, r, 2, 8, content or "—", color=TEXT, wrap=True, indent=1, bottom=RULE)
    span(ws, 10, 1, 8, "导出时的核查结果", bg=INK, color=PAPER, bold=True, indent=1)
    ws.row_dimensions[10].height = 28
    metrics = [
        ("重点核查", "high", RED),
        ("建议核对", "review", AMBER),
        ("提示", "info", TEAL),
        ("待核明细" if lines else "材料种类", "pending" if lines else "materials", INK),
    ]
    for i, (label, key, color) in enumerate(metrics):
        c = 1 + i * 2
        bg = MINT if i % 2 == 0 else MIST
        span(ws, 11, c, c + 1, label, color=INK, bg=bg, align="center")
        span(ws, 12, c, c + 1, counts[key], bg=bg, fmt=COUNT, align="center", color=color, size=16, bold=True)
    ws.row_dimensions[11].height = 24
    ws.row_dimensions[12].height = 32
    details = (
        (
            f"明细 {len(lines)} 行，计入 {counts['included']} 行，待核 {counts['pending']} 行，"
            f"排除 {counts['excluded']} 行，另有 {counts['outside']} 行框外候选。"
        )
        if lines
        else (
            f"图纸目录 {counts['index']} 行，材料 {counts['materials']} 行，原生表 {counts['native']} 张，"
            f"部件加工 {counts['parts']} 组，设备尺寸 {counts['references']} 条。"
        )
    )
    if counts["pairs"]:
        details += f" 另有 {counts['pairs']} 条二项尺寸未计价。"
    if counts["spatial"]:
        details += f" 共检查 {counts['spatial']} 块三维板件，发现 {counts['geometry']} 条核查事项。"
    if counts["ocr_pages"]:
        details += f" 扫描 {counts['ocr_pages']} 页，识别 {counts['ocr_cells']} 个文字框。"
    for r, value in [
        (14, details),
        (15, "核查结果来自图纸规则。每个问题可能涉及多行，请结合原图和工艺要求复核。"),
        (
            16,
            "此页记录导出时的状态。调整单价和计入范围后，请查看「汇总与看板」。"
            if lines
            else "未发现可报价的板件，已按源文件内容整理清单。",
        ),
    ]:
        span(ws, r, 1, 8, value, bg=MIST if r == 14 else PAPER, color=TEXT, indent=1, wrap=True)
        ws.row_dimensions[r].height = height_for(value, 120, minimum=23)
    destinations = [s for s in wb.sheetnames if s != ws.title]
    for i, name in enumerate(destinations):
        r, c = 18 + i // 4, 1 + (i % 4) * 2
        ws.row_dimensions[r].height = 28
        link(span(ws, r, c, c + 1, name, align="center", bg=MINT, separator=PAPER, bottom=PAPER), name, "A1")
    setup(ws, f"A1:H{max(20, 17 + (len(destinations) + 3) // 4)}", one_page=True)
