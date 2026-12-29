# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在调用方提供的暂存目录内写出明细、工作簿和预览，不提交目录。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from desktop_models import Project, Result

if TYPE_CHECKING:
    from quote_data import Line

    from .reader import Parsed

PREVIEW_LIMIT = 2000


def make_result(source: Path, workbook: Path, tables, lines, project: Project):
    from csv_to_quote_xlsx import REPORT_VIEWS

    from .checks import price_snapshot, statistics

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


def write(parsed: Parsed, lines: list[Line], stage: Path, progress=lambda _: None) -> Result:
    """把通过核查的数据写入本次暂存目录。调用方在成功后提交整个目录。"""
    from csv_to_quote_xlsx import create_workbook
    from export_factory_csv import write_reports_csv

    source, tables, project = parsed.source, parsed.tables, parsed.project
    if tables.cabinet is not None:
        from drawing.cabinet.exchange import write_model

        write_model(tables.cabinet.assembly, stage / "三维检查" / "柜体模型.json")
    if project.save_csv and not parsed.table_format:
        progress("写入 CSV 明细")
        write_reports_csv(source, tables, stage / "CSV", skip_empty=True)
    suffix = "定制产品报价表" if lines else "图纸清单"
    workbook = stage / f"{source.stem}_{suffix}.xlsx"
    progress(f"生成 Excel · {len(lines)} 行报价明细" if lines else "生成 Excel 图纸清单")
    create_workbook(source, tables.latest, workbook, tables=tables, project=project)
    progress("整理核查结果与预览")
    return make_result(source, workbook, tables, lines, project)
