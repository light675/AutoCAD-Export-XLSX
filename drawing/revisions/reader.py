# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""共用正常导出的读取顺序和检查规则，保留源表位置与报价行号。"""

from __future__ import annotations

from pathlib import Path

from desktop_models import Project
from drawing.naming.source import checksum
from drawing.pipeline import parse

from .model import Document, Part

MAX_LINES = 50000


def _location(record):
    if record.get("_source_row"):
        return f"{record['_source_sheet']} 第 {record['_source_row']} 行"
    handle = record.get("文字Handle")
    if handle:
        return (record.get("布局", "") + " · " + str(handle)).strip(" ·")
    return str(record.get("识别来源") or record.get("图框ID") or "")


def _part(line, index):
    r = line.source

    def get(key):
        return str(r.get(key) or "").strip()

    return Part(
        line=index,
        location=_location(r),
        customer=get("客户姓名"),
        code=line.code,
        name=line.name,
        mm=tuple(line.size),
        pieces=line.pieces,
        unit=line.unit,
        price=line.price if line.price is not None else r.get("_category_rate"),
        material=get("材料"),
        process=get("备注/工艺"),
        action=line.action,
        reason=line.reason,
        handle=get("图框Handle"),
        layout=get("布局"),
        title=get("所属图号/标题"),
        raw=get("原始行")[:4000],
        quantity_source=get("数量来源"),
    )


def load_document(path: Path, project: Project | None = None) -> Document:
    path = Path(path).absolute()
    source = checksum(path)
    data = parse(path, project or Project())
    if not data.tables.latest:
        raise ValueError(f"「{path.name}」中没有可对照的板件明细。材料目录和无尺寸文字不参与本次比较。")
    if len(data.tables.latest) > MAX_LINES:
        raise ValueError("每份文件最多比较 50000 行明细，请分开处理。")
    lines = data.check()
    warnings = []
    if data.tables.ocr_pages:
        warnings.append("含扫描识别或 PDF 文字，缺项也可能是识别或页码范围不同。")
    if data.table_format == "XLSX":
        warnings.append("按导入规则对照明细，未求值的公式与附加费不参与比较。")
        for issue in data.tables.issues:
            if issue.get("问题类型") == "工作表取值说明" and "旧台账未记录件数来源" in issue.get(
                "详细说明", ""
            ):
                warnings.append("旧台账未记录件数来源。件数为 1 时请对照原始标注确认是否为默认值。")
                break
    if data.tables.outside:
        warnings.append(f"框外候选 {len(data.tables.outside)} 行不在拆单清单内。")
    result = Document(path, source, [_part(line, i) for i, line in enumerate(lines, 10)], warnings)
    result.check()
    return result
