# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""独立核对本程序生成的墙面、立面和剖面。只在对应的 DXF 与 DWG 之间按句柄匹配。"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from dxf_reader import get_text_anchor

# 下料公式、独立板件轮廓和柜体实体已有各自的读取流程。
RECTANGLES = {"AX-WALL", "AX-BODY", "AX-DOOR", "AX-TRIM", "AX-LINING", "AX-CLAD", "AX-VOID"}
LAYERS = RECTANGLES | {"AX-DIM", "AX-HINGE", "AX-TEXT", "AX-TITLE"}


@dataclass(frozen=True)
class Element:
    layer: str
    points: tuple[float, ...]
    value: float | None = None
    label: str = ""
    problem: str = ""


@dataclass(frozen=True)
class Compared:
    handle: str
    layer: str
    reason: str
    left: float | None
    right: float | None
    dxf_point: tuple[float, ...]
    dwg_point: tuple[float, ...]


@dataclass(frozen=True)
class ViewAudit:
    left_count: int
    right_count: int
    dim_count: int
    changes: tuple[Compared, ...]
    same_dimensions: tuple[Compared, ...]

    def page(self, offset=0, limit=30, differences_only=True):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 80:
            raise ValueError("请从非负位置开始，每页取 1 至 80 个图面对象。")
        items = self.changes if differences_only else self.changes + self.same_dimensions
        return {
            "total": len(items),
            "offset": offset,
            "more": offset + limit < len(items),
            "dxf_count": self.left_count,
            "dwg_count": self.right_count,
            "dimensions": self.dim_count,
            "differences": len(self.changes),
            "unit": "mm",
            "rows": [asdict(r) for r in items[offset : offset + limit]],
            "scope": "按句柄核对 AX 视图图层。先列异常，可附全部相符尺寸。代表点为标注起点、矩形首点或文字锚点，不回传项目文字。",
        }


def _values(*points):
    data = tuple(float(value) for point in points for value in point)
    if not data or not all(math.isfinite(n) for n in data):
        raise ValueError("无效坐标。")
    return data


def _dim(e):
    if e.dimtype != 0 or not e.dxf.hasattr("defpoint2") or not e.dxf.hasattr("defpoint3"):
        raise ValueError("非线性标注或缺少界线。")
    p = _values(e.dxf.defpoint2, e.dxf.defpoint3, e.dxf.defpoint, (e.dxf.angle,))
    measured = float(e.get_measurement())
    if not math.isfinite(measured) or measured <= 0:
        raise ValueError("标注缺少可复测的长度。")
    problems = []
    if e.dxf.get("text", "") not in ("", "<>"):
        problems.append("标注文字被覆盖")
    style = e.override()
    factor = style.get("dimlfac", 1.0)
    if factor is not None and not math.isclose(factor, 1, rel_tol=1e-9):
        problems.append("标注比例非 1")
    if style.get("dimpost") not in (None, "", "<>") or style.get("dimrnd") or style.get("dimdec") != 3:
        problems.append("标注显示格式有变化")
    return Element("AX-DIM", p, round(measured, 6), problem="、".join(problems))


def _read(e, layer):
    kind = e.dxftype()
    if layer == "AX-DIM" and kind == "DIMENSION":
        return _dim(e)
    if layer in RECTANGLES and kind == "LWPOLYLINE":
        if not e.is_closed or len(e) != 4 or e.has_arc or e.has_width:
            raise ValueError("视图轮廓异常。")
        return Element(layer, _values(*e.vertices_in_wcs()))
    if layer == "AX-HINGE" and kind == "LINE":
        return Element(layer, _values(e.dxf.start, e.dxf.end))
    if layer in ("AX-TEXT", "AX-TITLE") and kind == "TEXT":
        # 居中文字保存到 DWG 后基线可能变化。使用用户给出的对齐点。
        return Element(layer, _values(get_text_anchor(e), (e.dxf.height, e.dxf.rotation)), label=e.dxf.text)
    raise ValueError("视图层含意外图元。")


def read_views(doc):
    result = {}
    for e in doc.modelspace():
        layer = e.dxf.get("layer", "")
        if layer not in LAYERS:
            continue
        if len(result) >= 60000:
            raise ValueError("视图对象超过 60000 个，请按房间拆分核验。")
        handle = e.dxf.handle or ""
        if not handle or handle in result:
            item = Element(layer, (), problem="缺少唯一句柄")
        else:
            try:
                item = _read(e, layer)
                if (
                    e.dxf.get("invisible", 0)
                    or doc.layers.get(layer).is_off()
                    or doc.layers.get(layer).is_frozen()
                ):
                    item = Element(layer, item.points, item.value, item.label, "对象或图层被隐藏")
            except MemoryError:
                raise
            except Exception:
                item = Element(layer, (), problem="无法核实图元类型或几何")
        result[handle] = item
    return result


def _difference(a, b, tolerance):
    if not a:
        return "仅在 DWG 中出现"
    if not b:
        return "DWG 缺少该图元"
    if a.problem or b.problem:
        return "，".join(title + part.problem for title, part in (("DXF ", a), ("DWG ", b)) if part.problem)
    if a.layer != b.layer:
        return f"图层从 {a.layer} 变为 {b.layer}"
    reasons = []
    if a.label != b.label:
        reasons.append("图面文字变化")
    if a.value is not None and b.value is not None and abs(a.value - b.value) > tolerance + 1e-8:
        reasons.append("标注实测长度变化")
    if len(a.points) != len(b.points) or any(
        abs(x - y) > tolerance + 1e-8 for x, y in zip(a.points, b.points)
    ):
        reasons.append("位置或几何变化")
    return "、".join(reasons)


def compare_views(left, right, tolerance):
    """两边均未得到标注时也须发出警告，不从相同的空清单得出一致结论。"""
    changes = []
    same = []
    count = 0
    for h in sorted(left.keys() | right.keys(), key=lambda v: (len(v), v)):
        a, b = left.get(h), right.get(h)
        layer = (a or b).layer
        reason = _difference(a, b, tolerance)
        if layer == "AX-DIM":
            count += 1
        elif not reason:
            continue
        change = Compared(
            h,
            layer,
            reason,
            a.value if a else None,
            b.value if b else None,
            tuple(round(v, 4) for v in a.points[:2]) if a else (),
            tuple(round(v, 4) for v in b.points[:2]) if b else (),
        )
        (changes if reason else same).append(change)
    for layer, label in (("AX-WALL", "视图外框"), ("AX-DIM", "尺寸标注")):
        if not any(p.layer == layer for p in left.values()) and not any(
            p.layer == layer for p in right.values()
        ):
            changes.append(Compared("", layer, "两份文件均缺少" + label, None, None, (), ()))
    return ViewAudit(len(left), len(right), count, tuple(changes), tuple(same))
