# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""桌面、命令行服务和 Python 接口共用的解析、校验与生成流程，无需启动 Qt。"""

from __future__ import annotations

import logging
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from desktop_models import DEMO_NAME, Project, Result
from drawing.scans.types import SCAN_SUFFIXES
from export_cli import unused

if TYPE_CHECKING:
    from export_factory_csv import ExportTables
    from quote_data import Line


class ExportFolder:
    """仅管理本次新建的临时目录。多个实例同时导出也不会覆盖已完成的报价。"""

    def __init__(self, output: Path):
        output.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=output, prefix=".cad-work-", ignore_cleanup_errors=True)
        self.path = Path(self.temp.name)

    def finish(self, result: Result):
        if not (self.path / result.workbook).is_file():
            raise OSError("未找到已生成的工作簿。")
        target = self.path.parent / f"{Path(result.filename).stem}_导出"
        for _ in range(10):
            dest = unused(target, folder=True)
            try:
                self.path.rename(dest)
                result.folder = str(dest)
                return dest
            except FileExistsError:
                continue
        raise OSError("输出目录正在使用，请换一个文件夹。")

    def close(self):
        self.temp.cleanup()


class HandleWarnings(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.duplicates = set()

    def emit(self, record):
        match = re.search(r"non-unique entity handle #([A-F0-9]+)", record.getMessage(), re.I)
        if match:
            self.duplicates.add(match[1])


def sample_drawing(path):
    """示例只含虚构的板件和图框。生成的 DXF 与用户图纸走相同的完整流程。"""
    import ezdxf

    doc = ezdxf.new("R2010", units=4)
    layout = doc.modelspace()
    doc.layers.add("图框", color=3)
    for i, body in enumerate(
        [
            r"B01 电视柜\P侧板 800×400×18=2 两面封边\P底板 1.8m×40cm×18mm=1",
            r"D02 收边条 1800*55*18=3",
            r"B03 层板 860×350×18=2",
            r"B03 层板 880×350×18=2",
            r"HB05 门板 800×420×18=两扇 现场复尺",
            r"T08 顶板 1800×410×18",
            r"背板 1760×760×9=1",
        ]
    ):
        x = (i % 3) * 1300
        y = -(i // 3) * 900
        layout.add_lwpolyline(
            [(x, y), (x + 1000, y), (x + 1000, y + 600), (x, y + 600)],
            close=True,
            dxfattribs={"layer": "图框"},
        )
        layout.add_text("下单日期 2026-06-18", dxfattribs={"insert": (x + 50, y + 640), "height": 16})
        layout.add_mtext(body, dxfattribs={"insert": (x + 60, y + 450), "char_height": 18})
    layout.add_text("备用条 450×30×12=2", dxfattribs={"insert": (-500, 100), "height": 12})
    doc.saveas(path)


@dataclass
class Parsed:
    source: Path
    tables: ExportTables
    project: Project
    table_format: str
    stage: Path | None = None

    def check(self, progress=lambda _: None) -> list[Line]:
        from desktop_checks import check_tables

        progress("核对版本、尺寸、数量与客户资料")
        return check_tables(self.tables, self.project, table_format=self.table_format)


def parse(
    source: Path | None, project: Project, stage: Path | None = None, progress=lambda _: None
) -> Parsed:
    """从源文件组装完整证据表。stage 为可选的样例和扫描复核附件目录。"""
    from drawing.parts_import import read_parts
    from export_factory_csv import ExportTables, add_issue, analyze_dxf

    project.validate()
    if project.logo:
        from PIL import Image

        try:
            with Image.open(project.logo) as img:
                if img.format not in ("PNG", "JPEG") or img.width * img.height > 30_000_000:
                    raise ValueError("请使用 3000 万像素以内的 PNG 或 JPEG 公司标志。")
                img.verify()
        except OSError as exc:
            raise ValueError("公司标志无法读取，请重新选择 PNG 或 JPEG。") from exc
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
    elif source.suffix.lower() == ".dxf":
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
            )
        finally:
            log.removeHandler(warnings)
        if warnings.duplicates:
            add_issue(
                tables.issues,
                "低-文件结构",
                "DXF 对象句柄重复",
                f"发现 {len(warnings.duplicates)} 个重复句柄，可能涉及非图形对象。请结合图层、坐标和原文定位。",
                raw="、".join(sorted(warnings.duplicates)[:80]),
            )
    else:
        raise ValueError("请选择 DXF、下料表、PDF 或扫描图片。")

    return Parsed(source, tables, project, table_format, stage)


def write(parsed: Parsed, lines: list[Line], stage: Path, progress=lambda _: None) -> Result:
    """把通过核查的数据写入本次暂存目录。调用方在成功后提交整个目录。"""
    from csv_to_quote_xlsx import create_workbook
    from desktop_checks import make_result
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


def export_to_stage(source: Path | None, stage: Path, project: Project, progress=lambda _: None) -> Result:
    parsed = parse(source, project, stage, progress)
    return write(parsed, parsed.check(progress), stage, progress)
