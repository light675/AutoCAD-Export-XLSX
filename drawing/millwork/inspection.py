# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""独立读取 DXF 下料公式与 DWG 实际板件。核验不借用预期尺寸替代测量值。"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from cutlist_parser import parse_block_cutlist
from drawing.dwg import _fingerprint
from dxf_reader import read_dxf_safely

from . import native
from .projection import ViewAudit, compare_views, read_views
from .solids import Model, check_solid_pair, expect_owner, read_solids

MAX_CUTS = 2400
ID = re.compile(r"G[0-9]{4,6}")
TOLERANCE = 0.01


@dataclass(frozen=True)
class Measure:
    code: str
    name: str
    length: float
    width: float
    thickness: float
    quantity: int
    handles: tuple[str, ...] = ()

    @property
    def size(self):
        return (self.length, self.width, self.thickness)

    def __post_init__(self):
        if not ID.fullmatch(self.code) or not self.name.strip() or len(self.name) > 80:
            raise ValueError("板件标识无效。")
        if not all(math.isfinite(n) and 0 < n <= 1e6 for n in self.size):
            raise ValueError("板件尺寸无效。")
        if type(self.quantity) is not int or not 1 <= self.quantity <= MAX_CUTS:
            raise ValueError("板件数量无效。")


@dataclass(frozen=True)
class Footprint:
    handle: str
    text_handle: str
    code: str
    corners: tuple[tuple[float, float], ...]
    thickness: float


@dataclass
class Reading:
    parts: list[Measure] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    model: Model | None = None
    contours: list[Footprint] = field(default_factory=list)


def read_formulas(path: Path) -> Reading:
    return _load_dxf(path)[0]


def _load_dxf(path: Path):
    if path.suffix.lower() != ".dxf":
        raise ValueError("请提供与成品对应的 DXF 文件。")
    doc, mode = read_dxf_safely(path)
    model = read_solids(doc)
    reading = Reading(model=model)
    reading.errors.extend("DXF " + message for message in model.errors)
    if doc.units != 4:
        reading.errors.append("DXF 单位不是毫米。")
    if mode == "recover":
        reading.errors.append("DXF 经恢复模式打开，请检查对象是否完整。")
    for entity in doc.modelspace():
        if entity.dxf.get("layer", "") != "AX-PART":
            continue
        handle = entity.dxf.handle
        if entity.dxftype() != "TEXT":
            reading.errors.append(f"公式层含非文字对象 {handle}。")
            continue
        found, errors = parse_block_cutlist(entity.dxf.text)
        if len(found) != 1 or errors or found[0]["qty_src"] == "未写默认1":
            reading.errors.append(f"公式 {handle} 缺少唯一板件或明确数量。")
            continue
        row = found[0]
        try:
            part = Measure(
                row["code"],
                row["name"],
                float(row["L"]),
                float(row["W"]),
                float(row["T"]),
                row["qty"],
                (handle,),
            )
        except (ValueError, TypeError):
            reading.errors.append(f"公式 {handle} 无法还原有效编号与三边尺寸。")
        else:
            reading.parts.append(part)
            try:
                owner = expect_owner(entity)
            except ValueError:
                reading.errors.append(f"公式 {handle} 柜号标记异常。")
            else:
                if owner:
                    model.owners[part.code] = owner
        if len(reading.parts) + len(reading.errors) > MAX_CUTS:
            raise ValueError("公式层记录过多，请分批核验。")
    if not reading.parts:
        reading.errors.append("未读到 AX-PART 下料公式。")
    return reading, doc


@dataclass
class _Shape:
    handle: str
    flags: int
    thickness: float
    vertices: list[tuple[float, float]] = field(default_factory=list)

    def extent(self):
        if len(self.vertices) != 4 or not self.flags & 1:
            raise ValueError("轮廓须闭合且仅含四个角点")
        xs, ys = map(set, zip(*self.vertices))
        if len(xs) != 2 or len(ys) != 2 or len(set(self.vertices)) != 4:
            raise ValueError("轮廓应为水平放置的矩形")
        for a, b in zip(self.vertices, self.vertices[1:] + self.vertices[:1]):
            if a[0] != b[0] and a[1] != b[1]:
                raise ValueError("轮廓存在斜边或自交")
        return min(xs), min(ys), max(xs), max(ys)


def _num(text):
    n = float(text)
    if not math.isfinite(n) or abs(n) > 1e9:
        raise ValueError("图形坐标无效。")
    return round(n, 6)


def _decode(text):
    """仅接受固定测量脚本的有限记录，不解释文字，不运行图纸中的任何内容。"""
    if len(text) > 64 * 1024 * 1024:
        raise ValueError("测量结果超限。")
    lines = [s for s in text.splitlines() if s.strip()]
    if not lines or lines[0] != "U|4" or not lines[-1].startswith("END|"):
        raise ValueError("DWG 测量不完整或图纸单位不是毫米。")
    if len(lines) > MAX_CUTS * 8 + 2:
        raise ValueError("板件记录过多，请分批核验。")
    shapes, labels, seen = [], [], set()
    errors = []
    current = None
    for n, line in enumerate(lines[1:-1], 2):
        match line.split("|"):
            case ["B", "AX-CUT", handle, flags, thickness]:
                current = _Shape(handle, int(flags), _num(thickness))
                shapes.append(current)
            case ["P", x, y] if current is not None:
                current.vertices.append((_num(x), _num(y)))
                continue
            case ["T", "AX-ID", handle, x, y, value]:
                labels.append((handle, _num(x), _num(y), value.strip()))
                current = None
            case ["ARC" | "PLANE"]:
                errors.append(f"测量记录 {n} 含弧边或非水平投影，无法验证。")
                continue
            case _:
                raise ValueError(f"测量记录第 {n} 行异常。请检查板件层图元。")
        if not re.fullmatch("[0-9a-fA-F]{1,16}", handle) or handle in seen:
            raise ValueError("DWG 实体句柄缺失或重复。")
        seen.add(handle)
    if lines[-1] != f"END|{len(seen)}" or len(shapes) > MAX_CUTS or len(labels) > MAX_CUTS:
        raise ValueError("DWG 测量数量与结束记录不符，或图元数量过多。")
    return shapes, labels, errors


def read_shapes(text: str) -> Reading:
    return _match_contours(*_decode(text))


def read_dxf_contours(doc) -> Reading:
    """直接量测试画的下料轮廓和板号，不从公式复制尺寸。"""
    shapes, labels = [], []
    for entity in doc.modelspace():
        layer = entity.dxf.get("layer", "")
        if layer not in {"AX-CUT", "AX-ID", "AX-PART", "AX-3D"}:
            continue
        handle = entity.dxf.handle
        if (
            not handle
            or entity.dxf.get("invisible", 0)
            or layer not in doc.layers
            or doc.layers.get(layer).is_off()
            or doc.layers.get(layer).is_frozen()
        ):
            raise ValueError(f"试画 {layer} 对象 {handle} 缺少句柄或不可见。")
        if layer in {"AX-PART", "AX-3D"}:
            continue
        if layer == "AX-CUT" and entity.dxftype() == "LWPOLYLINE":
            if (
                len(entity) != 4
                or entity.has_arc
                or entity.has_width
                or entity.dxf.elevation
                or entity.dxf.extrusion != (0, 0, 1)
            ):
                raise ValueError(f"试画轮廓 {handle} 需要 XY 平面的直边矩形。")
            shape = _Shape(handle, entity.dxf.flags, _num(entity.dxf.thickness))
            shape.vertices = [(_num(x), _num(y)) for x, y in entity.get_points("xy")]
            shapes.append(shape)
        elif layer == "AX-ID" and entity.dxftype() == "TEXT":
            point = entity.dxf.insert
            if point.z or entity.dxf.extrusion != (0, 0, 1) or entity.dxf.halign or entity.dxf.valign:
                raise ValueError(f"试画标记 {handle} 的定位方式不符。")
            labels.append((handle, _num(point.x), _num(point.y), entity.dxf.text.strip()))
        else:
            raise ValueError(f"试画 {layer} 对象 {handle} 类型异常。")
        if max(len(shapes), len(labels)) > MAX_CUTS:
            raise ValueError("试画轮廓或板号超过上限。")
    return _match_contours(shapes, labels, [])


def _match_contours(shapes, labels, errors):
    used = set()
    groups = defaultdict(list)
    contours = []
    for shape in shapes:
        try:
            x1, y1, x2, y2 = shape.extent()
            hits = [(h, t) for h, x, y, t in labels if x1 < x < x2 and y1 < y < y2]
            if len(hits) != 1 or hits[0][0] in used:
                raise ValueError("每块板内必须有一条独立的身份标记")
            handle, label = hits[0]
            code, _, name = label.partition(" ")
            used.add(handle)
            part = Measure(code, name.strip(), round(x2 - x1, 6), round(y2 - y1, 6), shape.thickness, 1)
            groups[part].append(shape.handle)
            contours.append(Footprint(shape.handle, handle, code, tuple(shape.vertices), shape.thickness))
        except ValueError as exc:
            errors.append(f"轮廓 {shape.handle} 无法测量。{exc}")
    for handle, *_ in labels:
        if handle not in used:
            errors.append(f"身份标记 {handle} 未找到唯一板件。")
    if not groups:
        errors.append("未能测量 AX-CUT 与 AX-ID 对应的板件。")
    parts = [Measure(p.code, p.name, *p.size, len(handles), tuple(handles)) for p, handles in groups.items()]
    return Reading(sorted(parts, key=lambda p: p.code), errors, contours=contours)


@dataclass(frozen=True)
class Difference:
    code: str
    left: Measure | None
    right: Measure | None
    fields: tuple[str, ...]


@dataclass
class Audit:
    formulas: Reading
    measurements: Reading
    items: list[Difference]
    dxf_id: str = ""
    dwg_id: str = ""
    views: ViewAudit | None = None

    @property
    def errors(self):
        return self.formulas.errors + self.measurements.errors

    @property
    def differences(self):
        return [r for r in self.items if r.fields]

    @property
    def matches(self):
        return (
            bool(self.items)
            and not self.errors
            and not self.differences
            and not (self.views and self.views.changes)
        )

    def summary(self):
        return {
            "一致": len(self.items) - len(self.differences),
            "差异": len(self.differences),
            "无法核验": len(self.errors),
            "DXF件数": sum(p.quantity for p in self.formulas.parts),
            "DWG件数": sum(p.quantity for p in self.measurements.parts),
            "两路一致": self.matches,
            "图面差异": len(self.views.changes) if self.views else None,
            "DXF视图对象": self.views.left_count if self.views else None,
            "DWG视图对象": self.views.right_count if self.views else None,
            "尺寸标注": self.views.dim_count if self.views else None,
            "DXF柜体实体": len(self.formulas.model.solids) if self.formulas.model is not None else None,
            "DWG柜体实体": len(self.measurements.model.solids)
            if self.measurements.model is not None
            else None,
        }


def compare(left: Reading, right: Reading, tolerance=TOLERANCE) -> Audit:
    if not 0 <= tolerance <= 1:
        raise ValueError("几何公差必须在 0 至 1 毫米之间。")
    before, after = defaultdict(list), defaultdict(list)
    for p in left.parts:
        before[p.code].append(p)
    for p in right.parts:
        after[p.code].append(p)
    rows = []
    solid_changes = check_solid_pair(left, right, tolerance)
    for code in sorted(before.keys() | after.keys() | solid_changes.keys()):
        flags = []
        aa, bb = before[code], after[code]
        a = aa[0] if len(aa) == 1 else None
        b = bb[0] if len(bb) == 1 else None
        if not aa:
            flags.append("DXF 缺编号")
        if not bb:
            flags.append("DWG 缺编号")
        if len(aa) > 1:
            flags.append("DXF 同号多条公式")
        if len(bb) > 1:
            flags.append("DWG 同号异名或异尺")
        if a and b:
            if a.name != b.name:
                flags.append("名称")
            for title, x, y in zip(("长", "宽", "厚"), a.size, b.size):
                if abs(x - y) > tolerance + 1e-8:
                    flags.append(title)
            if a.quantity != b.quantity:
                flags.append("数量")
        flags.extend(solid_changes.get(code, ()))
        rows.append(Difference(code, a, b, tuple(flags)))
    return Audit(left, right, rows)


def observations(dwg: Path):
    return native.observations(dwg, assembly=True)


def inspect_pair(dxf: Path, dwg: Path) -> Audit:
    dxf_id, dwg_id = (_fingerprint(p).hex() for p in (dxf, dwg))
    first, doc = _load_dxf(dxf)
    left_views = read_views(doc)
    del doc
    scan = observations(dwg)
    if isinstance(scan, native.Capture):
        second = read_shapes(scan.contours)
        second.model = scan.model
        second.errors.extend("DWG " + message for message in scan.model.errors)
    else:
        second = read_shapes(scan)
        second.errors.append("缺少独立 DWG 三维读取，无法核验实体。")
    if (dxf_id, dwg_id) != tuple(_fingerprint(p).hex() for p in (dxf, dwg)):
        raise ValueError("交付图在核验期间发生变化。请重新读取。")
    result = compare(first, second)
    if isinstance(scan, native.Capture) and scan.views is not None:
        result.views = compare_views(left_views, scan.views, TOLERANCE)
    else:
        second.errors.append("缺少 DWG 视图副本，图面未核验。")
    result.dxf_id, result.dwg_id = dxf_id, dwg_id
    return result
