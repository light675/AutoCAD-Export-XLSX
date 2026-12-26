# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""对照窗口和复核工作簿共用的值与来源说明。"""

from __future__ import annotations

from .catalog import Entry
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


def action_basis(part: Part):
    notes = []
    if part.reason:
        notes.append(part.reason)
    if part.quantity_source == "未写默认1":
        notes.append("未标件数，暂按 1 件")
    elif not part.quantity_source and part.pieces == 1:
        notes.append("表内为 1 件，未列件数来源")
    elif part.quantity_source and "数量" in part.reason:
        notes.append("件数来源  " + part.quantity_source)
    return "。".join(notes) or "未触发待核规则"


def action_headline(data):
    if data.is_catalog:
        return "    ".join(
            f"{title} {s['before']} → {s['after']}" for title, s in data.scope["sections"].items()
        )
    stats = data.action_summary
    before, after = stats["before_included"], stats["after_included"]
    return (
        f"计入 {before:,} → {after:,} 行。已配对明细中 {stats['changed']} 行处理变化，"
        f"改为计入 {stats['entered']} 行，改为不计入 {stats['left']} 行，待核和排除互转 {stats['other']} 行。"
    )


def brief(row: Change, part: Part | Entry | None):
    if part is None:
        return "—"
    if isinstance(part, Entry):
        fields = dict(part.fields)
        return "  ·  ".join(fields[key] or "—" for key in row.fields) if row.fields else part.name
    fields = values(part)
    if not row.fields:
        return f"{part.dimensions} mm\n{number(part.pieces)} 件 · {part.action}"
    return "\n".join(f"{k}  {fields[k] or '—'}" for k in row.fields)


def detail(row: Change, part: Part | Entry | None):
    if not part:
        return "无对应行"
    if isinstance(part, Entry):
        return part.location + "\n" + part.describe(row.fields) + "\n" + row.reason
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
    if row.action_changed:
        lines.insert(1, "处理依据    " + action_basis(part))
    elif part.reason:
        lines.append("核查说明    " + part.reason)
    if part.raw:
        lines.append("原文    " + part.raw)
    return "\n".join(lines)
