# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""按源文件类型读取证据表，保留原始行顺序和可选的图元定位信息。"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from desktop_models import DEMO_NAME, Project
from drawing.logo import verify_logo
from drawing.sample_plan import sample_drawing
from drawing.scans.types import SCAN_SUFFIXES

if TYPE_CHECKING:
    from export_factory_csv import ExportTables
    from quote_data import Line


class HandleWarnings(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.duplicates = set()

    def emit(self, record):
        match = re.search(r"non-unique entity handle #([A-F0-9]+)", record.getMessage(), re.I)
        if match:
            self.duplicates.add(match[1])


@dataclass
class Parsed:
    source: Path
    tables: ExportTables
    project: Project
    table_format: str
    stage: Path | None = None

    def check(self, progress=lambda _: None) -> list[Line]:
        from .checks import check_tables

        progress("核对版本、尺寸、数量与客户资料")
        return check_tables(self.tables, self.project, table_format=self.table_format)


def parse(
    source: Path | None,
    project: Project,
    stage: Path | None = None,
    progress=lambda _: None,
    *,
    with_locator=False,
) -> Parsed:
    """从源文件组装完整证据表。stage 为可选的样例和扫描复核附件目录。"""
    from drawing.parts_import import read_parts
    from export_factory_csv import ExportTables, add_issue, analyze_dxf

    project.validate()
    if project.logo:
        verify_logo(project.logo)
    if source is None:
        if stage is None:
            raise ValueError("内置示例需要输出目录。")
        source = stage / DEMO_NAME
        progress("生成内置 DXF 样例")
        sample_drawing(source)
    if not source.is_file():
        raise FileNotFoundError(f"找不到 {source.name}，请重新添加。")
    if source.stat().st_size == 0:
        raise ValueError("文件为空，请重新选择图纸或下料表。")
    table_format = source.suffix[1:].upper() if source.suffix.lower() in (".csv", ".xlsx") else ""
    if table_format:
        progress("读取下料表")
        loaded = read_parts(source, project.worksheet)
        rows = loaded.rows
        if not rows:
            raise ValueError("下料表只有表头，没有数据行。")
        tables = ExportTables(latest=rows)
        for warning in loaded.warnings:
            add_issue(tables.issues, "低-导入提示", "工作表取值说明", warning, obj=loaded.sheet)
            tables.issues[-1]["来源表"] = loaded.sheet
    elif source.suffix.lower() in SCAN_SUFFIXES:
        from drawing.scans.pipeline import analyze_scan

        tables = analyze_scan(source, project.scan, stage=stage, progress=progress)
    elif source.suffix.lower() in (".dxf", ".dwg"):
        from dxf_reader import FRAME_LAYERS, PROCESS_LAYERS

        log = logging.getLogger("ezdxf")
        warnings = HandleWarnings()
        log.addHandler(warnings)
        try:
            tables = analyze_dxf(
                source,
                frame_layers=project.frame_layers or FRAME_LAYERS,
                part_layers=project.part_layers or PROCESS_LAYERS,
                layouts=project.layouts,
                drawing_unit=project.unit,
                progress=progress,
                with_locator=with_locator,
            )
        finally:
            log.removeHandler(warnings)
        if warnings.duplicates:
            add_issue(
                tables.issues,
                "低-文件结构",
                "CAD 对象句柄重复",
                f"发现 {len(warnings.duplicates)} 个重复句柄，可能涉及非图形对象。请结合图层、坐标和原文定位。",
                raw="、".join(sorted(warnings.duplicates)[:80]),
            )
    else:
        raise ValueError("请选择 DWG、DXF、下料表、PDF 或扫描图片。")

    return Parsed(source, tables, project, table_format, stage)
