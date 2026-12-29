# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""复核扫描候选。编辑仅作用于新工作簿，保留首次识别原文和定位号。"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from drawing.columns import DIMS
from drawing.files import publish_copy
from quote_data import number

from .types import MAX_PAGES, MAX_TOTAL_BOXES, Word

EDITABLE = ("部件编号", "部件名称", *DIMS, "数量", "备注/工艺")


def check_evidence(records, pages):
    """定位号、页码和坐标必须同时有效，防止切换页面时关联错位。"""
    if not isinstance(records, list) or len(records) > MAX_TOTAL_BOXES:
        raise ValueError("复核原文记录数量异常。")
    lines = {}
    for line in records:
        key = line["定位号"]
        n = line["页码"]
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"P\d{3,8}-\d{4,8}", key)
            or type(n) is not int
            or n not in pages
            or int(key[1:].split("-")[0]) != n
            or key in lines
        ):
            raise ValueError("扫描定位号重复或与页码不一致。")
        x1, y1, x2, y2 = (line[k] for k in ("左", "上", "右", "下"))
        if not (0 <= x1 < x2 <= pages[n]["像素宽"] and 0 <= y1 < y2 <= pages[n]["像素高"]):
            raise ValueError("扫描定位坐标异常。")
        score = line.get("置信度")
        if score is not None and (type(score) not in (int, float) or not 0 <= score <= 1):
            raise ValueError("扫描文字分数异常。")
        for k in ("识别原文", "类型", "核查提示", "关联标注"):
            if not isinstance(line.get(k, ""), str) or len(line.get(k, "")) > 100000:
                raise ValueError("扫描原始文字格式异常。")
        if "识别原文" not in line:
            raise ValueError("缺少扫描原文。")
        lines[key] = line
    return lines


def _headers(values, lines, pages):
    result = {}
    for key, cells in values.items():
        if key not in lines or lines[key].get("类型") != "表头" or not isinstance(cells, list):
            raise ValueError("复核记录中的表头定位异常。")
        if len(cells) > 150:
            continue
        page = pages[lines[key]["页码"]]
        words = []
        for cell in cells:
            if cell["页码"] != lines[key]["页码"] or cell["定位号"] != key:
                raise ValueError("复核表头跨页或错位。")
            text = cell["文字"]
            left, top, right, bottom = (cell[k] for k in ("左", "上", "右", "下"))
            if not isinstance(text, str) or not (
                0 <= left < right <= page["像素宽"] and 0 <= top < bottom <= page["像素高"]
            ):
                raise ValueError("表头位置或文字无效。")
            words.append(Word(text, 1.0, left, top, right, bottom))
        result[key] = words
    return result


def _words(values, lines):
    """兼容没有文字框缓存的早期进度。所有坐标必须位于原定位范围内。"""
    if not isinstance(values, list) or len(values) > MAX_TOTAL_BOXES:
        raise ValueError("扫描文字框数量异常。")
    pages = {}
    for item in values:
        if not isinstance(item, list) or len(item) != 7:
            raise ValueError("扫描文字框格式无效。")
        anchor, text, score, x1, y1, x2, y2 = item
        entry = lines[anchor]
        if (
            not isinstance(text, str)
            or len(text) > 32000
            or any(type(v) is not int for v in (x1, y1, x2, y2))
            or not (entry["左"] <= x1 < x2 <= entry["右"] and entry["上"] <= y1 < y2 <= entry["下"])
            or score is not None
            and (type(score) not in (int, float) or not 0 <= score <= 1)
        ):
            raise ValueError("扫描文字框与原文定位不符。")
        pages.setdefault(entry["页码"], []).append(
            Word(text, 1.0 if score is None else score, x1, y1, x2, y2)
        )
    return pages


@dataclass
class Review:
    directory: Path
    pages: dict[int, dict]
    lines: dict[str, dict]
    items: list[dict]
    digest: str
    base_keys: frozenset[str]
    source: str = ""
    headers: dict[str, list[Word]] = field(default_factory=dict)
    words: dict[int, list[Word]] = field(default_factory=dict)

    @classmethod
    def open(cls, folder: Path) -> Review:
        directory = Path(folder) / "扫描复核"
        data_path = directory / "review.json"
        if data_path.stat().st_size > 128 * 1024 * 1024:
            raise ValueError("复核记录过大。请按页分批导出。")
        try:
            raw = data_path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            data = json.loads(raw)
            if data["version"] != 1:
                raise ValueError("复核记录的版本不受支持。")
            pages = {p["页码"]: p for p in data["pages"]}
            if not 1 <= len(pages) <= MAX_PAGES or len(pages) != len(data["pages"]):
                raise ValueError("复核页数异常或页码重复。")
            for n, page in pages.items():
                if type(n) is not int or not 1 <= n <= 99_999_999:
                    raise ValueError("页码无效。")
                if not all(type(page[k]) is int and 1 <= page[k] <= 10000 for k in ("像素宽", "像素高")):
                    raise ValueError("无法读取复核图像的尺寸。")
                if type(page.get("明细")) is not int or page["明细"] < 0:
                    raise ValueError("扫描页明细计数异常。")
            lines = check_evidence(data["lines"], pages)
            items = data["items"]
            if (
                not isinstance(items, list)
                or len(items) > MAX_TOTAL_BOXES
                or any(r["图框ID"] not in lines for r in items)
            ):
                raise ValueError("扫描原文与明细无法对应。")
            headers = _headers(data.get("headers", {}), lines, pages)
            return cls(
                directory,
                pages,
                lines,
                items,
                digest,
                frozenset(lines),
                data.get("source", ""),
                headers,
                _words(data.get("words", []), lines),
            )
        except (
            KeyError,
            TypeError,
            AttributeError,
            UnicodeError,
            json.JSONDecodeError,
            RecursionError,
        ) as exc:
            raise ValueError("复核文件已损坏，请重新导出原始扫描件。") from exc

    def image(self, page: int) -> Path:
        if page not in self.pages:
            raise ValueError("未找到对应的页面。")
        return self.directory / f"page-{page:04d}.jpg"

    @staticmethod
    def reader(evidence):
        if evidence.get("类型") in ("手工框选", "框选重读", "框选表格"):
            return evidence["类型"]
        return "PDF 文字层" if evidence.get("置信度") is None else "OCR"

    def export(self, target: Path, rows: list[dict], project, source: str) -> Path:
        from csv_to_quote_xlsx import create_workbook
        from desktop_models import Project
        from drawing.conversion.checks import check_tables
        from export_factory_csv import ExportTables, add_issue

        if not rows:
            raise ValueError("请至少保留一条明细。")
        project = project or Project()
        project.validate()
        counts = Counter(row.get("图框ID", "") for row in rows)
        per_page = Counter()
        for key, n in counts.items():
            if key in self.lines:
                per_page[self.lines[key]["页码"]] += n
        pages = [{**data, "明细": per_page[n]} for n, data in self.pages.items()]
        tables = ExportTables(ocr_pages=pages, ocr_lines=list(self.lines.values()))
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
                    "识别来源": self.reader(evidence) + " 人工复核 · " + anchor,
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
