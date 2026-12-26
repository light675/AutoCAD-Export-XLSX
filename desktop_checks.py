# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""对同一批下料数据进行可回溯的规则核查，供软件界面和工作簿共用。"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from cutlist_parser import comparison_text, normalize_text
from desktop_models import Project, Result
from drawing.billing import line_amount, units_for
from drawing.quote_template import line_price
from quote_data import prepare_lines
from review_groups import collect_groups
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

LEVELS = ("高", "中", "低", "提")
PREVIEW_LIMIT = 2000


def drawing_clients(rows):
    return sorted({r["客户姓名"].strip() for r in rows if r.get("客户姓名", "").strip()})


def check_tables(tables, project: Project, *, from_csv=False, table_format=""):
    """补充独立于图纸格式的检查。保留 DXF 原客户字段，绝不改写历史归组依据。"""
    if from_csv and not table_format:
        table_format = "CSV"
    issues = tables.issues

    def add(level, reason, description, *, obj="", raw="", source=None):
        row = source or {}
        issues.append(
            {
                "级别": level,
                "问题类型": reason,
                "来源表": (row.get("识别来源") or f"下料 {table_format}") if table_format else "图纸扫描",
                "对象/编号": obj,
                "详细说明": description,
                "布局": row.get("布局", ""),
                "关联图框Handle": row.get("图框Handle") or row.get("文字Handle", ""),
                "中心X": row.get("图框中心X", ""),
                "中心Y": row.get("图框中心Y", ""),
                "原始内容": raw or row.get("原始行", ""),
            }
        )

    clients = drawing_clients(tables.latest)
    if len(clients) > 1:
        add(
            "高-客户混用",
            "同一文件含多位客户",
            "请按客户分开核对，避免合并计价。源客户保留在明细台账。",
            raw="、".join(clients),
        )
    if (
        clients
        and project.customer
        and normalize_text(project.customer).casefold()
        not in {normalize_text(name).casefold() for name in clients}
    ):
        add(
            "高-客户核对",
            "填写的客户与源文件不一致",
            "抬头使用本次填写的客户，请在对外发送前核对源文件或分批导出。",
            obj=project.customer,
            raw="、".join(clients),
        )

    lines = prepare_lines(tables.latest)
    # 将规范标点与空白后相同的下料记录分组，避免同一柜体下的不同板件被误判。
    # 多个安装位置可以使用相同板件，因此始终保留明细，由用户决定取舍。
    if table_format:
        repeated = defaultdict(list)
        for row_number, line in enumerate(lines, 10):
            if line.action == "计入":
                key = tuple(
                    sorted(
                        (k, comparison_text(v) if isinstance(v, str) else v)
                        for k, v in line.source.items()
                        if k not in {"识别来源", "_source_row", "_source_sheet"}
                    )
                )
                repeated[key].append((row_number, line))
        for group in repeated.values():
            if len(group) < 2:
                continue
            _, first = group[0]
            positions = "、".join(str(pos) for pos, _ in group[:15])
            if len(group) > 15:
                positions += "等"
            add(
                "中-核对用量",
                f"{table_format} 存在相同明细",
                f"报价第 {positions} 行共 {len(group)} 条明细在统一全半角和空白后相同。请核对安装位置及用量，已全部保留待核。",
                obj=first.code,
                source=first.source,
            )
            for _, line in group:
                line.source["疑似待复核/提示"] = f"{table_format} 明细相同，请核对用量"
    unnumbered = defaultdict(list)
    for index, line in enumerate(lines, 10):
        if line.action == "排除":
            continue
        row = line.source
        label = line.code or line.frame or f"报价第 {index} 行"
        if not line.code:
            unnumbered[line.frame or "无图框"].append(line)
        if table_format and line.reason:
            add(
                "中-下料数据",
                "下料明细待核",
                f"报价第 {index} 行 · {line.reason}。请核对对应源数据。",
                obj=label,
                source=row,
            )
        if project.sheet_size and line.unit == "平方" and all(line.size[:2]):
            length, width = sorted(line.size[:2], reverse=True)
            stock_l, stock_w = sorted(project.sheet_size, reverse=True)
            if length > stock_l or width > stock_w:
                add(
                    "中-材料尺寸",
                    "超出所选板材尺寸",
                    f"报价第 {index} 行，{length:g} × {width:g} mm 超过 {stock_l:g} × {stock_w:g} mm。"
                    "已考虑旋转 90°，请确认能否拼接或更换板材。",
                    obj=label,
                    source=row,
                )
                note = row.get("疑似待复核/提示", "")
                row["疑似待复核/提示"] = "；".join(filter(None, [note, "超出板材尺寸"]))
    if unnumbered and not table_format:
        add(
            "中-编号缺失",
            "板件未标编号",
            f"共 {sum(map(len, unnumbered.values()))} 行。请在台账中按图框查找，无编号记录保留待核。",
            obj=f"{len(unnumbered)} 组",
            raw="、".join(unnumbered),
        )
    for reason, groups in collect_groups(lines, 10):
        if reason == "明细相同":
            frames = [g[0][1].frame for g in groups]
            add(
                "中-可能重复",
                "无编号图框明细相同",
                f"{len(groups)} 组的名称、规格、数量和工艺一致。可能是不同安装位置，请回图确认后再计入。",
                obj=" / ".join(frames),
                raw="、".join(r.name for _, r in groups[0]),
                source=groups[0][0][1].source,
            )
    lines = prepare_lines(tables.latest)
    from drawing.cabinet.tryfit import attach_trials

    attach_trials(tables, lines, add)
    missing = sum(line.action == "计入" and line_price(line, project.prices) is None for line in lines)
    if missing:
        add(
            "提示-未定价",
            "计入行尚未定价",
            f"{missing} 行缺少单价。请在分类单价页批量填价，或在报价页 J 列逐项填写。",
        )
    issues.sort(key=lambda a: LEVELS.index(a["级别"][0]) if a["级别"][0] in LEVELS else 4)
    return lines


def statistics(tables, lines):
    severity = Counter(item["级别"][:1] for item in tables.issues)
    actions = Counter(r.action for r in lines)
    return {
        "total": len(lines),
        "included": actions["计入"],
        "pending": actions["待核"],
        "excluded": actions["排除"],
        "outside": len(tables.outside),
        "high": severity["高"],
        "review": severity["中"] + severity["低"],
        "info": severity["提"],
        "issues": len(tables.issues),
        "index": len(tables.index),
        "materials": len(tables.materials),
        "parts": len(tables.parts),
        "references": len(tables.references),
        "blocks": len(tables.blocks),
        "native": len(tables.native_tables),
        "texts": len(tables.texts),
        "pairs": len(tables.pairs),
        "ocr_pages": len(tables.ocr_pages),
        "ocr_lines": len(tables.ocr_lines),
        "ocr_cells": len(tables.ocr_cells),
        "spatial": len(tables.panels),
        "geometry": len(tables.geometry),
        "trial_candidates": len(tables.fit_summary),
        "contacts": len(tables.contacts),
    }


def price_snapshot(lines, prices):
    """按工作簿的计价单位逐行四舍五入到分。缺价、全待核均不返回合计。"""
    amounts = []
    subtotal = 0
    included = 0
    missing = 0
    for line in lines:
        price = line_price(line, prices)
        amount = ""
        if line.action == "计入":
            included += 1
            if price is None:
                missing += 1
            else:
                units = units_for(line.pieces, line.unit, line.size)
                cents = int(line_amount(price, units) * 100)
                subtotal += cents
                amount = f"{cents // 100}.{cents % 100:02d}"
        amounts.append([line.unit, str(price) if price is not None else "", amount])
    values = {"unpriced": missing}
    if included and not missing:
        values["subtotal_cents"] = subtotal
    return values, amounts


def make_result(source: Path, workbook: Path, tables, lines, project: Project):
    from csv_to_quote_xlsx import REPORT_VIEWS

    result = Result(source.name, workbook.name, statistics(tables, lines))
    if tables.locator:
        result.locator = tables.locator
        keys = ("布局", "图框ID", "图框Handle", "文字Handle", "部件编号", "原始行")
        result.sources = [
            {k: str(line.source.get(k, ""))[:600] for k in keys} for line in lines[:PREVIEW_LIMIT]
        ]
    from dataclasses import asdict

    from drawing.cabinet.layout import outlines

    result.outlines = [asdict(o) for o in outlines(tables.latest)[:PREVIEW_LIMIT]]
    result.fit_cases = [asdict(c) for c in tables.fit_cases[:PREVIEW_LIMIT]]
    result.issues = [{k: str(v)[:2000] for k, v in row.items()} for row in tables.issues[:PREVIEW_LIMIT]]
    if lines:
        prices, amounts = price_snapshot(lines, project.prices)
        result.counts.update(prices)
        headers = [
            "报价行",
            "编号",
            "部件名称",
            "长 mm",
            "宽 mm",
            "厚 mm",
            "件数",
            "处理",
            "图框",
            "单位",
            "单价",
            "计入金额",
            "工艺与核对事项",
        ]
        data = [
            [
                str(i + 10),
                x.code[:500],
                x.name[:500],
                *["" if v is None else str(v) for v in (*x.size, x.pieces)],
                x.action,
                x.frame[:500],
                *amounts[i],
                x.remark[:1000],
            ]
            for i, x in enumerate(lines[:PREVIEW_LIMIT])
        ]
        result.previews["下料明细"] = (headers, data, len(lines))
    for field, title, _, columns in REPORT_VIEWS:
        rows = getattr(tables, field)
        if not rows or field == "issues":
            continue
        if field == "materials":
            rows = sorted(rows, key=lambda row: row["材料编号"])
        data = [[str(r.get(k, ""))[:500] for k in columns] for r in rows[:PREVIEW_LIMIT]]
        result.previews[title] = (list(columns), data, len(rows))
    for i, table in enumerate(tables.native_tables[:20], 1):
        count = min(32, len(table.rows[0]))
        data = [[v[:500] for v in row[:count]] for row in table.rows[:PREVIEW_LIMIT]]
        result.previews[f"原生表 {i:02d}"] = ([f"列 {j + 1}" for j in range(count)], data, len(table.rows))
    return result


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
