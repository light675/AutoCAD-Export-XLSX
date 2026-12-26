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


def load_document(path: Path, project: Project | None = None, *, catalog_only=False) -> Document:
    path = Path(path).absolute()
    cad = path.suffix.lower() in {".dwg", ".dxf"}
    if type(catalog_only) is not bool or (catalog_only and not cad):
        raise ValueError("只比目录需选择两份 DXF 或 DWG 图纸。")
    source = checksum(path)
    data = parse(path, project or Project())
    if cad and (catalog_only or not data.tables.latest):
        from .catalog import extract_catalog

        entries = tuple(extract_catalog(data.tables))
        if not entries:
            raise ValueError(f"「{path.name}」中没有可对照的图纸目录、材料或设备标注。请核对图层和范围。")
        if len(entries) > MAX_LINES:
            raise ValueError("每份图纸最多比较 50000 行目录与标注，请按图层拆分。")
        notes = []
        if data.tables.latest:
            notes.append(f"本次选择只比目录，另有 {len(data.tables.latest)} 行板件未比较。")
        if data.tables.issues:
            notes.append(f"另有 {len(data.tables.issues)} 条识别或核查提示，请打开单份导出结果查看。")
        result = Document(path, source, [], notes, entries)
        result.check()
        return result
    if not data.tables.latest:
        raise ValueError(f"「{path.name}」中没有可对照的板件明细。请核对文件内容及选项。")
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
