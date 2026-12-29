# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从毫米制 DXF 的模型空间获取有编号的说明和定位外框。"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from drawing.cad_query import CadReader
from dxf_reader import clean_cad_text, extract_mtext_plain, get_text_anchor

from .brief import Issue
from .fields import INDEX, MAX_ROWS
from .geometry import EPS, Rect
from .interview import MAX_TEXT
from .speech import fragments

_LAYERS = {
    "墙面": "walls",
    "墙体": "walls",
    "柜体": "cabinets",
    "护墙板": "cladding",
    "毛洞": "casings",
    "避让区": "obstacles",
    "固定避让区": "obstacles",
}
_FRAME = re.compile(r"(" + "|".join(_LAYERS) + r")[ _-]+([A-Za-z][A-Za-z0-9_-]{0,14})")


@dataclass
class Reference:
    lines: list[tuple[str, str]] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    ignored: int = 0

    def add(self, line, handle):
        if len(self.lines) >= 200 or sum(len(v) + 1 for v, _ in self.lines) + len(line) > MAX_TEXT:
            raise ValueError("参考图的编号说明过多，请按房间拆分。")
        self.lines.append((line, handle))

    def problem(self, handle, message):
        if len(self.issues) >= MAX_ROWS:
            raise ValueError("参考图有过多无法确认的对象，请按房间拆分。")
        self.issues.append(Issue("reference." + handle, f"参考图 {handle}，{message}", "待核"))


def _rectangle(entity):
    if (
        not entity.is_closed
        or len(entity) != 4
        or entity.has_arc
        or entity.has_width
        or entity.dxf.get("thickness", 0)
        or entity.dxf.extrusion != (0, 0, 1)
    ):
        raise ValueError
    points = list(entity.vertices_in_wcs())
    if any(not all(math.isfinite(v) for v in p) or abs(p.z) > EPS for p in points):
        raise ValueError
    xs, ys = {p.x for p in points}, {p.y for p in points}
    if len(xs) != 2 or len(ys) != 2 or len(set(points)) != 4:
        raise ValueError
    if any(a.x != b.x and a.y != b.y for a, b in zip(points, points[1:] + points[:1])):
        raise ValueError
    return Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _dimensions(box, section, walls):
    values = {"宽度": box.w, "高度": box.h}
    if section != "walls":
        matches = [(code, wall, handle) for code, wall, handle in walls if wall.contains(box)]
        if len(matches) != 1:
            raise ValueError("无法归到唯一墙面，请核对外框位置和墙号。")
        wall_id, wall, wall_handle = matches[0]
        values["左距"] = box.x - wall.x
        if section == "casings":
            if abs(box.z - wall.z) > EPS:
                raise ValueError("毛洞底部未落在墙面基线，请核对标高。")
        else:
            values["底高"] = box.z - wall.z
    if any(abs(v - round(v, 3)) > EPS for v in values.values()):
        raise ValueError("定位尺寸超过毫米小数点后三位，请核实。")
    fields = [f"{k} {v:.3f}" for k, v in values.items()]
    if section != "walls":
        fields.append("墙号 " + wall_id)
    return "，".join(fields), wall_handle if section != "walls" else ""


def _locate(frames, labels, out):
    """同类图层的无编号外框只能采用框内明确标记的唯一同类编号。"""
    indexed = {}
    for section, code, box, handle in frames:
        if not code:
            found = {
                owner
                for key, owner, x, y in labels
                if section == key and box.x < x < box.right and box.z < y < box.top
            }
            if len(found) != 1:
                out.problem(handle, "外框内缺少同类编号或对应多个编号，请仅标明一个构件。")
                continue
            code = found.pop()
        if code in indexed:
            out.problem(handle, f"{code} 对应多个外框，请核对范围和编号。")
            continue
        indexed[code] = section, box, handle
    walls = [(code, box, handle) for code, (key, box, handle) in indexed.items() if key == "walls"]
    for code, (section, box, handle) in indexed.items():
        try:
            dimensions, wall = _dimensions(box, section, walls)
        except ValueError as exc:
            out.problem(handle, f"{code} {exc}")
            continue
        location = handle + (f"、墙框 {wall}" if wall else "")
        out.add(f"{INDEX[section].title} {code}，{dimensions}", location)


def read_reference(path: Path, digest: str) -> Reference:
    """只按显式标记解释几何。图框、任意闭合线、块、标注替换文字均不能决定尺寸。"""
    doc, mode, _ = CadReader().load(path, digest)
    if doc.units != 4 or mode.endswith("recover"):
        raise ValueError("请提供无需恢复、已明确设置毫米单位的 DXF 立面图。")
    out = Reference()
    frames, labels = [], []
    for entity in doc.modelspace():
        kind = entity.dxftype()
        layer = entity.dxf.get("layer", "0")
        tag = _FRAME.fullmatch(layer)
        handle = entity.dxf.handle or "?"
        if kind not in ("TEXT", "MTEXT") and not tag and layer not in _LAYERS:
            out.ignored += 1
            continue
        if (
            entity.dxf.get("invisible", 0)
            or layer not in doc.layers
            or doc.layers.get(layer).is_off()
            or doc.layers.get(layer).is_frozen()
        ):
            out.problem(handle, "对象或图层不可见，请确认是否纳入本次范围。")
            continue
        if kind in ("TEXT", "MTEXT"):
            raw = extract_mtext_plain(entity) if kind == "MTEXT" else clean_cad_text(entity.dxf.text)
            if len(raw) > MAX_TEXT:
                raise ValueError("参考图单条文字过长，请拆分后核对。")
            for line in raw.splitlines():
                parts = list(fragments(line.strip()))
                if any(p.section for p in parts):
                    out.add(line.strip(), handle)
                    for part in parts:
                        if part.owner:
                            labels.append((part.section, part.owner, *get_text_anchor(entity)))
                elif line.strip():
                    out.ignored += 1
            continue
        section, code = (_LAYERS[tag[1]], tag[2].upper()) if tag else (_LAYERS[layer], "")
        if kind != "LWPOLYLINE":
            out.problem(handle, f"{code} 需要闭合矩形外框，请核对图层和编号。")
            continue
        if len(frames) >= MAX_ROWS * (len(INDEX) - 1):
            raise ValueError("参考图定位外框过多，请分批。")
        try:
            frames.append((section, code, _rectangle(entity), handle))
        except ValueError:
            out.problem(handle, f"{code} 外框需为 XY 平面上无弧、无宽度的水平竖直闭合矩形。")
    _locate(frames, labels, out)
    if not out.lines:
        out.problem("model", "未找到项目、编号说明或命名外框，请核对图层及模型空间中的编号。")
    return out
