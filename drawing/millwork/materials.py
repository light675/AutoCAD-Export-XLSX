# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""按构件编号读取用料。原板规格、构件外廓和下料尺寸各有不同含义。"""

from __future__ import annotations

import re
import unicodedata

from drawing.tabular import read_sheets

from .brief import Issue, _read
from .fields import CODE, INDEX, MAX_ROWS

_HEADERS = {
    "编号": "id",
    "构件编号": "id",
    "柜号": "id",
    "材质": "material",
    "材料": "material",
    "材质饰面": "material",
    "饰面": "material",
    "板厚": "thickness",
    "背板厚": "back",
    "背板厚度": "back",
    "纹理": "grain",
    "筒子板厚": "lining",
    "套线厚": "trim_thickness",
    "原板长": "stock_length",
    "原板宽": "stock_width",
}
_STOCK = {"stock_length", "stock_width"}
_TYPES = {"cabinets", "casings", "cladding"}


def _header(text):
    label = unicodedata.normalize("NFKC", text).strip()
    label = re.sub(r"\s*[（(](?:mm|毫米)[）)]$", "", label, flags=re.I)
    return _HEADERS.get(label, "")


def material_facts(path, owners, add, issues):
    """add 接收分组、构件编号、字段、原始值和来源位置。所有风险都保留为阻断项。"""
    sheets = read_sheets(path)
    supplied = set()
    rows = 0
    for sheet in sheets:
        if sheet.hidden or not any(any(row) for row in sheet.rows):
            continue
        headers = [_header(value) for value in sheet.rows[0]]
        if (
            "id" not in headers
            or "material" not in headers
            or "" in headers
            or len(set(headers)) != len(headers)
            or any(any(row[len(headers) :]) for row in sheet.rows[1:])
        ):
            issues.append(
                Issue(
                    "materials.header",
                    f"材料表「{sheet.title}」请保留唯一的构件编号、材质以及对应的板厚、背板厚、纹理、筒子板厚、套线厚、原板长或原板宽列。下料表不能代替构件用料表。",
                    "格式",
                )
            )
            continue
        for r, row in enumerate(sheet.rows[1:], 1):
            if not any(row):
                continue
            rows += 1
            if rows > MAX_ROWS * len(_TYPES):
                raise ValueError("材料行数过多，请按房间拆分。")
            label = f"{sheet.title} 第 {r + 1} 行"
            if any(
                (r, c) in sheet.formulas or v.lstrip().startswith(("=", "+", "-", "@"))
                for c, v in enumerate(row)
            ):
                issues.append(Issue("materials", f"{label} 含公式或非字面量，请改用已确认的值。", "格式"))
                continue
            try:
                code = _read(CODE, sheet.cell(r, headers.index("id")))
            except ValueError:
                code = None
            section = owners.get(code)
            if section not in _TYPES:
                issues.append(
                    Issue(
                        "materials.id",
                        f"{label} 的编号 {code or '未填'} 未对应唯一木作构件，请核对。",
                        "待核",
                    )
                )
                continue
            if not sheet.cell(r, headers.index("material")).strip():
                issues.append(Issue("materials.material", f"{label} 请注明 {code} 的材质。"))
                continue
            supplied.add(code)
            for c, key in enumerate(headers):
                raw = sheet.cell(r, c).strip()
                if not raw:
                    continue
                target = "project" if key in _STOCK else section
                if key not in INDEX[target].names():
                    issues.append(
                        Issue("materials", f"{label} 第 {c + 1} 列不适用于 {code}，请核对材料用途。", "冲突")
                    )
                    continue
                add(target, "" if target == "project" else code, key, raw, f"{label} 第 {c + 1} 列")
    if not rows:
        issues.append(Issue("materials", "请提供含有效构件编号和材质的可见材料表。"))
    for code, section in owners.items():
        if section in _TYPES and code not in supplied:
            issues.append(Issue("materials." + code, f"材料清单缺少 {code}，请核对构件的材质与板厚。"))
