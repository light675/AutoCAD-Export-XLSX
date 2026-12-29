# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""独立扫描模型空间；只对无歧义的轴对齐矩形提出可重算的补标建议。"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from drawing.millwork.reference import _rectangle

from .operations import MAX_COORD

MAX_ENTITIES = 60000
CHECKED = {"LINE", "CIRCLE", "ARC", "LWPOLYLINE", "DIMENSION", "TEXT", "MTEXT", "HATCH"}


@dataclass
class Review:
    counts: Counter = field(default_factory=Counter)
    problems: list = field(default_factory=list)
    additions: list = field(default_factory=list)
    dimensions: int = 0
    managed: bool = False
    dimension_lines: set = field(default_factory=set)

    def note(self, handle, message, level="待核"):
        self.problems.append({"handle": handle, "level": level, "message": message})

    @property
    def errors(self):
        return [p for p in self.problems if p["level"] == "错误"]

    def summary(self, offset=0, limit=30):
        if not 1 <= limit <= 80 or offset < 0:
            raise ValueError("请使用非负的起点和 1 至 80 的每页条数。")
        return {
            "entities": sum(self.counts.values()),
            "types": dict(self.counts.most_common(50)),
            "dimensions": self.dimensions,
            "managed": self.managed,
            "issue_count": len(self.problems),
            "errors": len(self.errors),
            "issues": self.problems[offset : offset + limit],
            "offset": offset,
            "more": offset + limit < len(self.problems),
            "additions": len(self.additions),
            "unchecked_types": sorted(self.counts.keys() - CHECKED),
            "scope": "模型空间二维几何、同层重线、可见性、线性标注和可补矩形。"
            "不判定未展开块、工艺与安装安全。AX 成品需另做板件和实体核验。",
        }


def _key(a, b):
    return tuple(sorted(tuple(round(v, 6) for v in p[:2]) for p in (tuple(a), tuple(b))))


def _valid(values):
    return all(math.isfinite(v) and abs(v) <= MAX_COORD for v in values)


def geometry_manifest(doc):
    """核对回读后每个可编辑图元的实际几何，防止同数量的错位、缩放或掉字漏检。"""
    def coords(values):
        return tuple(round(v, 8) for v in values)

    rows = {}
    for e in doc.modelspace():
        kind = e.dxftype()
        if kind not in CHECKED:
            continue
        tag = e.dxf
        key = (tag.handle, kind, tag.layer)
        if kind == "LINE":
            datum = (coords(tag.start), coords(tag.end))
        elif kind in ("CIRCLE", "ARC"):
            datum = (coords(tag.center), tag.radius, coords(tag.extrusion))
            if kind == "ARC":
                datum += (tag.start_angle, tag.end_angle)
        elif kind == "LWPOLYLINE":
            datum = (e.closed, tag.elevation, tag.thickness, coords(tag.extrusion),
                     tuple(coords(p) for p in e.get_points("xyseb")))
        elif kind == "DIMENSION":
            datum = (tag.text, e.dimtype, coords(tag.defpoint),
                     tuple(coords(tag.get(k)) for k in ("defpoint2", "defpoint3") if tag.hasattr(k)))
        elif kind == "HATCH":
            datum = (tag.solid_fill, tuple(tuple(coords(p) for p in getattr(path, "vertices", ()))
                                           for path in e.paths))
        else:
            datum = (tag.text, coords(tag.insert), tag.height if kind == "TEXT" else tag.char_height,
                     tag.rotation, tag.style)
        rows[key] = datum
    return rows


def _measure(e, review):
    handle = e.dxf.handle
    if e.dxf.get("text", "") not in ("", "<>"):
        review.note(handle, "标注文字已覆盖实测值，请核对。", "错误")
    if e.dimtype not in (0, 1):
        review.note(handle, "非线性标注，未核对其测量值。")
        return
    a, b = e.dxf.defpoint2, e.dxf.defpoint3
    if not _valid([*a, *b, *e.dxf.defpoint]):
        raise ValueError
    length = float(e.get_measurement())
    if not math.isfinite(length) or length <= 0:
        raise ValueError
    if not math.isclose(e.override().get("dimlfac", 1.0), 1.0, abs_tol=1e-9):
        review.note(handle, "标注显示比例不是 1。", "错误")
    if not e.dxf.get("geometry") or not e.get_geometry_block():
        review.note(handle, "标注的显示块缺失。", "错误")
    review.dimensions += 1
    if not a.z and not b.z and math.isclose(length, a.distance(b), abs_tol=1e-5):
        review.dimension_lines.add(_key(a, b))


def _shape(e, review):
    handle, kind = e.dxf.handle, e.dxftype()
    if kind == "DIMENSION":
        _measure(e, review)
    elif kind == "LINE":
        a, b = e.dxf.start, e.dxf.end
        if not _valid([*a, *b]) or a.distance(b) < 1e-6:
            raise ValueError
        return ("line", *sorted((tuple(a), tuple(b))))
    elif kind in ("CIRCLE", "ARC"):
        if not _valid([*e.dxf.center, e.dxf.radius]) or e.dxf.radius <= 0:
            raise ValueError
        if kind == "CIRCLE":
            return ("circle", tuple(e.dxf.center), tuple(e.dxf.extrusion), e.dxf.radius)
        if (
            not _valid([e.dxf.start_angle, e.dxf.end_angle])
            or not (e.dxf.end_angle - e.dxf.start_angle) % 360
        ):
            raise ValueError
    elif kind == "LWPOLYLINE":
        if not 2 <= len(e) <= 20000 or (e.closed and len(e) < 3):
            raise ValueError
        if not all(_valid(p) for p in e.vertices_in_wcs()):
            raise ValueError
        if any(a == b for a, b in zip(e.vertices(), list(e.vertices())[1:])):
            review.note(handle, "折线含连续重复点。", "错误")
        if len(e) == 4 and e.closed:
            try:
                box = _rectangle(e)
            except ValueError:
                return None
            return ("rect", box.x, box.z, box.right, box.top)
    elif kind in ("TEXT", "MTEXT"):
        if not _valid(e.dxf.insert) or not e.dxf.text.strip():
            raise ValueError
        if kind == "TEXT" and (not _valid([e.dxf.height]) or e.dxf.height <= 0):
            raise ValueError
    elif kind == "HATCH" and not len(e.paths):
        raise ValueError
    return None


def _missing(review, boxes):
    marked = review.dimension_lines.copy()
    for handle, (x, y, right, top) in boxes:
        offset = max(12, max(top - y, right - x) / 8)
        for end, base, label in (([right, y], [x, y - offset], "宽"), ([x, top], [x - offset, y], "高")):
            start = [x, y]
            key = _key(start, end)
            other = _key((x, top), (right, top)) if label == "宽" else _key((right, y), (right, top))
            if key in marked or other in marked:
                continue
            marked.add(key)
            if not _valid(base):
                review.note(handle, "外侧没有足够的标注空间，请手工排布。")
                continue
            review.additions.append({"op": "dimension", "start": start, "end": end, "base": base})
            review.note(handle, f"矩形缺少{label}度标注，可按几何实测补齐。", "可补全")


def review_document(doc, *, recovered=False):
    m = doc.modelspace()
    if len(m) > MAX_ENTITIES:
        raise ValueError("模型空间超过 60000 个对象，请分区处理。")
    review = Review()
    if recovered:
        review.note("", "图纸需要恢复读取，请先在 CAD 中核对并另存。", "错误")
    if doc.units != 4:
        review.note("", "图纸没有明确使用毫米，不能按毫米补图。", "错误")
    if not len(m):
        review.note("", "模型空间没有图元。", "错误")
    boxes, seen = [], {}
    for e in m:
        kind, layer = e.dxftype(), e.dxf.get("layer", "0")
        handle = e.dxf.handle or "?"
        review.counts[kind] += 1
        if layer.upper().startswith("AX-"):
            review.managed = True
        if layer not in doc.layers:
            review.note(handle, "图层未定义。", "错误")
            continue
        definition = doc.layers.get(layer)
        if e.dxf.get("invisible", 0) or definition.is_off() or definition.is_frozen():
            review.note(handle, "图元或所在图层不可见，未自动修改。")
            continue
        try:
            shape = _shape(e, review)
        except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError, IndexError):
            review.note(handle, f"{kind} 存在无效几何、缺失内容或坐标越界。", "错误")
            continue
        if not shape or layer.upper().startswith("AX-"):
            continue
        key = layer.casefold(), shape
        if key in seen:
            review.note(handle, f"与同层图元 {seen[key]} 重合，请核对重复轮廓。", "错误")
        elif shape[0] == "rect" and not definition.is_locked() and layer not in ("图框", "DEFPOINTS"):
            boxes.append((handle, shape[1:]))
        seen[key] = handle
    if not review.managed and doc.units == 4 and not recovered:
        _missing(review, boxes)
    review.problems.sort(key=lambda p: p["level"] != "错误")
    return review
