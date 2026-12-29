# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只读的参考资料入口。候选匹配和批准写入分别由 suggest 和 save 处理。"""

from __future__ import annotations

from pathlib import Path

from drawing.files import checksum

from .source import as_item, inspect_table
from .types import Item

CAD = (".dxf", ".dwg")


def reference_rows(path: Path) -> list[Item]:
    """保留预览接口的完整参考行和原始顺序。"""
    if path.suffix.casefold() in CAD:
        from export_factory_csv import analyze_dxf

        tables = analyze_dxf(path)
        return [
            as_item(row, f"R{i}", path.suffix[1:].upper(), i, 0) for i, row in enumerate(tables.latest, 1)
        ]
    return inspect_table(path).rows


def known_reference(path: Path, *, allow_cad: bool = False) -> tuple[str, list[Item]]:
    """读取带版本的已命名行。校订仅接受参考明细，表格补名还允许已授权的 CAD。"""
    if allow_cad and path.suffix.casefold() in CAD:
        digest = checksum(path)
        rows = reference_rows(path)
    else:
        source = inspect_table(path)
        digest, rows = source.digest, source.rows
    return digest, [row for row in rows if not row.missing]
