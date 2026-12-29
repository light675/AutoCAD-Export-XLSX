# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""独立于文件格式的下料核查、计数和按行计价。"""

from __future__ import annotations

from collections import Counter, defaultdict

from cutlist_parser import comparison_text, normalize_text
from desktop_models import Project
from drawing.billing import line_amount, units_for
from drawing.quote_template import line_price
from quote_data import prepare_lines
from review_groups import collect_groups

LEVELS = ("高", "中", "低", "提")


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
