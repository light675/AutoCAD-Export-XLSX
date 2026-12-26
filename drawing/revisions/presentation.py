# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""对照窗口和复核工作簿共用的值与来源说明。"""

from __future__ import annotations

from .model import Change, Part


def number(value):
    return "—" if value is None else f"{value:.12g}"


def values(part: Part):
    return {
        "名称": part.name,
        "尺寸": part.dimensions + " mm",
        "件数": number(part.pieces),
        "单位": part.unit,
        "单价": number(part.price),
        "材料": part.material,
        "工艺": part.process,
        "处理": part.action,
    }


def brief(row: Change, part: Part | None):
    if part is None:
        return "—"
    fields = values(part)
    if not row.fields:
        return f"{part.dimensions} mm\n{number(part.pieces)} 件 · {part.action}"
    return "\n".join(f"{k}  {fields[k] or '—'}" for k in row.fields)


def detail(row: Change, part: Part | None):
    if not part:
        return "无对应行"
    lines = [f"{part.location_text()}    ·    本次报价行 {part.line}"]
    if part.customer:
        lines.append("客户    " + part.customer)
    if part.handle or part.title:
        lines.append("所在图框    " + "   ".join(filter(None, [part.handle, part.title])))
    fields = values(part)
    order = [*row.fields, *(key for key in fields if key not in row.fields)]
    for k in order:
        prefix = "● " if k in row.fields else ""
        lines.append(f"{prefix}{k}    {fields[k] or '—'}")
    if part.reason:
        lines.append("核查说明    " + part.reason)
    if part.raw:
        lines.append("原文    " + part.raw)
    return "\n".join(lines)
