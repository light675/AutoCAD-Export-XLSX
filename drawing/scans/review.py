# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""复核扫描候选。编辑仅作用于新工作簿，保留首次识别原文和定位号。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from drawing.columns import DIMS
from drawing.files import publish_copy
from quote_data import number

from .types import MAX_PAGES, MAX_TOTAL_BOXES

EDITABLE = ("部件编号", "部件名称", *DIMS, "数量", "备注/工艺")


@dataclass
class Review:
    directory: Path
    pages: dict[int, dict]
    lines: dict[str, dict]
    items: list[dict]

    @classmethod
    def open(cls, folder: Path) -> Review:
        directory = Path(folder) / "扫描复核"
        data_path = directory / "review.json"
        if data_path.stat().st_size > 128 * 1024 * 1024:
            raise ValueError("复核记录过大。请按页分批导出。")
        try:
            data = json.loads(data_path.read_text(encoding="utf-8"))
            if data["version"] != 1:
                raise ValueError("复核记录的版本不受支持。")
            pages = {int(p["页码"]): p for p in data["pages"]}
            if not 1 <= len(pages) <= MAX_PAGES or len(data["lines"]) > MAX_TOTAL_BOXES:
                raise ValueError("复核页数或文字数量异常。")
            for page in pages.values():
                if not all(1 <= int(page[k]) <= 10000 for k in ("像素宽", "像素高")):
                    raise ValueError("无法读取复核图像的尺寸。")
            lines = {r["定位号"]: r for r in data["lines"]}
            for key, row in lines.items():
                if not re.fullmatch(r"P\d{3,8}-\d{4,8}", key) or row["页码"] not in pages:
                    raise ValueError("扫描定位信息不完整。")
                if not all(0 <= int(row[k]) <= 10000 for k in ("左", "上", "右", "下")):
                    raise ValueError("扫描定位坐标异常。")
            items = data["items"]
            if any(r["图框ID"] not in lines for r in items):
                raise ValueError("扫描原文与明细无法对应。")
            return cls(directory, pages, lines, items)
        except (KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
            raise ValueError("复核文件已损坏，请重新导出原始扫描件。") from exc

    def image(self, page: int) -> Path:
        if page not in self.pages:
            raise ValueError("未找到对应的页面。")
        return self.directory / f"page-{page:04d}.jpg"

    def export(self, target: Path, rows: list[dict], project, source: str) -> Path:
        from csv_to_quote_xlsx import create_workbook
        from desktop_checks import check_tables
        from desktop_models import Project
        from export_factory_csv import ExportTables, add_issue

        if not rows:
            raise ValueError("请至少保留一条明细。")
        project = project or Project()
        project.validate()
        tables = ExportTables(ocr_pages=list(self.pages.values()), ocr_lines=list(self.lines.values()))
        for n, row in enumerate(rows, 1):
            anchor = row.get("图框ID")
            evidence = self.lines.get(anchor)
            if evidence is None:
                raise ValueError(f"第 {n} 行的定位号无效。")
            fields = {key: str(row.get(key, "")).strip() for key in EDITABLE}
            action = row.get("处理", "待核")
            if action not in {"计入", "待核", "排除"}:
                raise ValueError(f"第 {n} 行的处理方式无效。")
            if action == "计入":
                validate_included(fields, n)
            if action == "待核":
                add_issue(
                    tables.issues,
                    "中-扫描复核",
                    "该行尚未确认",
                    "请对照原图核查尺寸、数量和名称。",
                    obj=anchor,
                    raw=evidence["识别原文"],
                )
            tables.latest.append(
                {
                    **fields,
                    "图框ID": anchor,
                    "文字Handle": anchor,
                    "原始行": evidence["识别原文"],
                    "布局": f"第 {evidence['页码']} 页",
                    "识别来源": ("PDF 文字层" if evidence.get("置信度") is None else "OCR")
                    + " 人工复核 · "
                    + anchor,
                    "数量来源": "人工复核",
                    "版本状态": {"计入": "已复核", "待核": "扫描待核", "排除": "复核作废"}[action],
                    "类别": row.get("类别", "板件/线条"),
                }
            )
        check_tables(tables, project)
        return publish_copy(
            target,
            lambda temp: create_workbook(
                Path(Path(source).name),
                tables.latest,
                temp,
                tables=tables,
                project=project,
            ),
        )


def validate_included(fields, row_number: int):
    if not fields["部件名称"] or not fields["部件编号"]:
        raise ValueError(f"第 {row_number} 行缺少编号或名称，请补齐或保持待核。")
    for key in DIMS:
        value = number(fields[key], dim=True)
        if value is None or value <= 0:
            raise ValueError(f"第 {row_number} 行的{key}无效，请修正或保持待核。")
    qty = number(fields["数量"], quantity=True)
    if qty is None or qty <= 0 or not float(qty).is_integer():
        raise ValueError(f"第 {row_number} 行的数量应为正整数。")
