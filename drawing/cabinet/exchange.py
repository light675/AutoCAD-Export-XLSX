# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""三维柜体 JSON 与板件坐标表的读写。只接受明确的坐标语义，拒绝把长宽厚猜成位置。"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict
from pathlib import Path

from drawing.files import publish_copy
from drawing.tabular import Sheet, read_sheets

from .model import DEFAULT_GROUP, MAX_PANELS, ROLES, Assembly, Bounds, Panel

CENTER = ("中心X(mm)", "中心Y(mm)", "中心Z(mm)")
LOW = ("起点X(mm)", "起点Y(mm)", "起点Z(mm)")
SIZE = ("局部X(mm)", "局部Y(mm)", "局部Z(mm)")
ANGLES = ("旋转X(°)", "旋转Y(°)", "旋转Z(°)")
BOUND_LOW = ("外廓最小X", "外廓最小Y", "外廓最小Z")
BOUND_HIGH = ("外廓最大X", "外廓最大Y", "外廓最大Z")
COLUMNS = (
    "柜号",
    "编号",
    "部件名称",
    "类别",
    *CENTER,
    *SIZE,
    *ANGLES,
    "固定",
    "铰链",
    "来源",
    "数据类型",
    *BOUND_LOW,
    *BOUND_HIGH,
)
TABLE_ROLES = {v: k for k, v in ROLES.items()}
HINGES = {
    "左": "left",
    "右": "right",
    "左开": "left",
    "右开": "right",
    "无": "",
    "left": "left",
    "right": "right",
    "": "",
}


def to_payload(assembly: Assembly) -> dict:
    assembly.validate()
    return {"version": 1, "unit": "mm", **asdict(assembly)}


def from_payload(data: dict) -> Assembly:
    if not isinstance(data, dict) or data.get("version", 1) != 1 or data.get("unit", "mm") != "mm":
        raise ValueError("仅支持以 mm 为单位的第 1 版三维数据。")
    raw = data.get("panels")
    if not isinstance(raw, list) or len(raw) > MAX_PANELS:
        raise ValueError(f"panels 应为不超过 {MAX_PANELS} 条的数组。")
    try:
        panels = [Panel(**d) for d in raw]
        limits = {k: Bounds(**v) for k, v in data.get("limits", {}).items()}
    except (TypeError, KeyError, AttributeError) as exc:
        raise ValueError("板件或柜体边界字段无效。请核对示例 JSON。") from exc
    notes = data.get("notes", [])
    if (
        not isinstance(notes, list)
        or len(notes) > 2000
        or any(not isinstance(x, str) or len(x) > 2000 for x in notes)
    ):
        raise ValueError("notes 应为说明文本数组。")
    result = Assembly(panels, limits, data.get("origin", "坐标数据"), notes, data.get("inferred", False))
    result.validate()
    return result


def write_model(assembly: Assembly, target: Path) -> Path:
    if target.suffix.casefold() == ".csv":
        from export_factory_csv import csv_value

        def writer(path):
            with path.open("w", encoding="utf-8-sig", newline="") as fp:
                output = csv.DictWriter(fp, COLUMNS)
                output.writeheader()
                for row in panel_rows(assembly):
                    output.writerow({k: csv_value(v) for k, v in row.items()})

        return publish_copy(target, writer)
    if target.suffix.casefold() != ".json":
        raise ValueError("请将三维板件保存为 JSON 或 CSV。")
    data = json.dumps(to_payload(assembly), ensure_ascii=False, indent=2, allow_nan=False)
    return publish_copy(target, lambda tmp: tmp.write_text(data, encoding="utf-8"))


def _formatted(values):
    return tuple(round(n, 7) or 0 for n in values)


def panel_rows(assembly: Assembly):
    assembly.validate()
    for p in assembly.panels:
        result = {
            "柜号": p.group,
            "编号": p.code,
            "部件名称": p.name,
            "类别": ROLES[p.kind],
            **dict(zip(CENTER, _formatted(p.center))),
            **dict(zip(SIZE, _formatted(p.size))),
            **dict(zip(ANGLES, _formatted(p.rotation))),
            "固定": "是" if p.anchor else "否",
            "铰链": {"left": "左", "right": "右", "": ""}[p.hinge],
            "来源": p.source,
            "数据类型": "参数推演" if assembly.inferred else "实测或导入",
        }
        if bounds := assembly.limits.get(p.group):
            result.update(zip(BOUND_LOW, _formatted(bounds.low)))
            result.update(zip(BOUND_HIGH, _formatted(bounds.high)))
        yield result


def _key(value):
    return re.sub(r"[\s()（）_°-]|mm|毫米", "", value.casefold())


ALIASES = {
    "柜号": ("group", "cabinet", "柜体编号", "柜体ID"),
    "编号": ("code", "id", "部件编号", "板件编号", "零件编号"),
    "部件名称": ("name", "part name", "名称", "板件名称"),
    "类别": ("role", "板件类型", "类型"),
    "固定": ("anchor", "固定件", "是否固定"),
    "铰链": ("hinge", "铰链方向"),
}
for axis, xyz in enumerate("xyz"):
    ALIASES[CENTER[axis]] = ("center" + xyz, "c" + xyz, xyz + "中心")
    ALIASES[LOW[axis]] = ("min" + xyz, xyz + "min", "最小" + xyz, xyz + "起点")
    ALIASES[SIZE[axis]] = ("size" + xyz, "d" + xyz, "尺寸" + xyz, xyz + "尺寸", "轴长" + xyz)
    ALIASES[ANGLES[axis]] = ("rotation" + xyz, "r" + xyz, xyz + "角", "绕" + xyz)
LABELS = {
    _key(n): canonical for canonical in (*COLUMNS, *LOW) for n in (canonical, *ALIASES.get(canonical, ()))
}


def _fields(header):
    names = [LABELS.get(_key(label)) for label in header]
    fields = {n: i for i, n in enumerate(names) if n}
    if not set(SIZE).issubset(fields):
        return None
    if any(names.count(name) > 1 for name in fields):
        raise ValueError("坐标表包含重复列名。")
    if not (set(CENTER).issubset(fields) ^ set(LOW).issubset(fields)):
        raise ValueError("坐标表请填写一组中心 XYZ 或起点 XYZ，不要混合填写。")
    if set(LOW) & fields.keys() and set(CENTER) & fields.keys():
        raise ValueError("同一坐标表不能混合中心和起点。")
    if not {"编号", "部件名称"}.issubset(fields):
        raise ValueError("坐标表需要板件编号和名称。")
    return fields


def _vec(row, keys):
    return tuple(row[k] for k in keys)


def _fixed(value):
    if value.casefold() in ("0", "否", "false", "no", ""):
        return False
    if value.casefold() in ("1", "是", "true", "yes", "固定"):
        return True
    raise ValueError("固定列应填写是或否。")


def panel_from_row(row: dict) -> Panel:
    role = str(row.get("类别", "")).strip()
    hinge = str(row.get("铰链", "")).strip().casefold()
    if hinge not in HINGES:
        raise ValueError("铰链列应填写左、右或留空。")
    attrs = {
        "group": row.get("柜号") or DEFAULT_GROUP,
        "role": TABLE_ROLES.get(role, role or "auto"),
        "anchor": _fixed(str(row.get("固定", ""))),
        "hinge": HINGES[hinge],
        "source": str(row.get("来源", "")),
        "rotation": tuple(row.get(k) or 0 for k in ANGLES),
    }
    if LOW[0] in row:
        return Panel.from_min(row["编号"], row["部件名称"], _vec(row, LOW), _vec(row, SIZE), **attrs)
    return Panel(row["编号"], row["部件名称"], _vec(row, CENTER), _vec(row, SIZE), **attrs)


def from_sheet(sheet: Sheet) -> Assembly | None:
    found = next(
        ((i, fields) for i, header in enumerate(sheet.rows[:80]) if (fields := _fields(header))), None
    )
    if found is None:
        return None
    i, fields = found
    result = Assembly(origin="板件坐标表")
    for r, values in enumerate(sheet.rows[i + 1 :], i + 1):
        if not any(s.strip() for s in values):
            continue
        if any((r, idx) in sheet.formulas for idx in fields.values()):
            raise ValueError(f"坐标表第 {r + 1} 行含公式，请复制并粘贴为数值后导入。")
        row = {k: sheet.cell(r, c).strip() for k, c in fields.items()}
        try:
            panel = panel_from_row(row)
            if any(row.get(k) for k in (*BOUND_LOW, *BOUND_HIGH)):
                bounds = Bounds(_vec(row, BOUND_LOW), _vec(row, BOUND_HIGH))
                if result.limits.setdefault(panel.group, bounds) != bounds:
                    raise ValueError("同一柜号有不一致的边界数据。")
        except (ValueError, KeyError) as exc:
            raise ValueError(f"「{sheet.title}」第 {r + 1} 行数据无效。{exc}") from exc
        result.panels.append(panel)
        result.inferred |= row.get("数据类型") == "参数推演"
    result.validate()
    return result


def read_model(path: Path, *, unit="mm") -> Assembly:
    ext = path.suffix.casefold()
    if ext in (".dxf", ".dwg"):
        from .dxf import read_model as read_dxf

        model = read_dxf(path, unit)
        if not model.panels:
            description = " ".join(model.notes[:3]) or "二维平面图可以先导出，再从整柜外廓推演。"
            raise ValueError("未找到可验证的矩形三维实体。" + description)
        return model
    if ext == ".json":
        if path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("三维数据文件过大，请按柜拆分。")
        return from_payload(json.loads(path.read_text(encoding="utf-8-sig")))
    matches = [m for sheet in read_sheets(path) if not sheet.hidden and (m := from_sheet(sheet))]
    if len(matches) > 1:
        raise ValueError("工作簿中有多张坐标表，请将要检查的表单独另存。")
    if not matches:
        raise ValueError("未找到板件坐标。请参照三维板件示例填写中心 XYZ 与局部三轴尺寸。")
    return matches[0]
