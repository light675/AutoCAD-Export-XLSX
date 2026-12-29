# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只读复测新生成的局部 DXF，分别核实视图、标注、板件轮廓和柜体实体。"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from drawing.dwg import _fingerprint

from .assembly_reference import require_design
from .inspection import TOLERANCE, _load_dxf, compare, read_dxf_contours
from .plan import Plan
from .projection import RECTANGLES, read_views
from .views import details


def _match(actual, wanted, name):
    if len(actual) != len(wanted):
        raise ValueError(f"试画{name}数量不符，预期 {len(wanted)}，实测 {len(actual)}。")
    for (label, coords), (kind, target) in zip(sorted(actual), sorted(wanted), strict=True):
        if label != kind or any(abs(a - b) > TOLERANCE + 1e-8 for a, b in zip(coords, target, strict=True)):
            raise ValueError(f"试画{name} {label} 与方案位置或尺寸不一致，请核对图层和标注。")


def _views(doc, scope, *, allow_missing=False):
    elements = read_views(doc)
    actual, dimensions, frames, hinges = [], [], [], []
    for handle, entity in elements.items():
        if entity.problem:
            raise ValueError(f"试画图元 {handle} 无法核验。{entity.problem}")
        pts = entity.points
        if entity.layer in RECTANGLES:
            points = list(zip(pts[::3], pts[1::3], strict=True))
            if (
                any(pts[2::3])
                or len(set(points)) != 4
                or any(x != a and y != b for (x, y), (a, b) in zip(points, points[1:] + points[:1]))
            ):
                raise ValueError(f"试画图元 {handle} 不是平面矩形。")
            xs, ys = zip(*points, strict=True)
            corner = min(xs), min(ys)
            if entity.layer == "AX-WALL":
                frames.append(corner)
            actual.append((entity.layer, (*corner, max(xs) - min(xs), max(ys) - min(ys))))
        elif entity.layer == "AX-DIM":
            if any(pts[2:9:3]):
                raise ValueError(f"试画标注 {handle} 不在视图平面。")
            dimensions.append((pts[-1], (pts[0], pts[1], pts[3], pts[4], entity.value)))
        elif entity.layer == "AX-HINGE":
            hinges.append(("AX-HINGE", pts))
    (unit,) = scope.units
    drawings = details(unit)
    if len(frames) != len(drawings):
        raise ValueError("局部试画的立面或剖面数量不符。")
    wanted, lengths, edges = [], [], []
    for (x, y), view in zip(sorted(frames), drawings, strict=True):
        wanted.append(("AX-WALL", (x, y, view.w, view.h)))
        for mark in view.marks:
            box = mark.box.move(x, y)
            wanted.append(("AX-" + mark.pen, (box.x, box.z, box.w, box.h)))
            for start, end in view.edges(mark):
                edges.append(("AX-HINGE", (x + start[0], y + start[1], 0, x + end[0], y + end[1], 0)))
        for horizontal in (True, False):
            ticks = view.ticks(horizontal)
            for a, b in [(0, view.w if horizontal else view.h), *zip(ticks, ticks[1:])]:
                if horizontal:
                    lengths.append((0, (x + a, y, x + b, y, b - a)))
                else:
                    lengths.append((90, (x, y + a, x, y + b, b - a)))
    _match(actual, wanted, "立面与剖面轮廓")
    _match(hinges, edges, "开向线")
    missing = 0
    if allow_missing and len(dimensions) < len(lengths):

        def signatures(rows):
            return Counter((angle, *(round(v, 6) for v in coords)) for angle, coords in rows)

        found, expected = signatures(dimensions), signatures(lengths)
        if found - expected:
            raise ValueError("已有标注与方案不符，不能仅补缺失标注。")
        missing = sum((expected - found).values())
    else:
        _match(dimensions, lengths, "尺寸标注")
    return len(frames), len(dimensions), missing


def review_sample_dxf(scope: Plan, path: Path) -> dict:
    """scope 是 Plan.sample() 的结果。失败时不返回通过标记，也不替代 DWG 复核。"""
    return _measure(scope, path, allow_missing=False)


def _measure(scope, path, *, allow_missing):
    path = Path(path)
    digest = _fingerprint(path).hex()
    formulas, doc = _load_dxf(path)
    for layer, color in scope.colors.items():
        if layer not in doc.layers or doc.layers.get(layer).color != color:
            raise ValueError(f"图层 {layer} 的索引色与已采用的设计知识不符。")
    require_design(scope, formulas)
    measured = read_dxf_contours(doc)
    report = compare(scope.expected(), measured)
    if not report.matches:
        errors = report.errors or [f"{d.code} 板号、件数或三边尺寸不符" for d in report.differences]
        raise ValueError("局部 DXF 轮廓与方案不符。" + "。".join(errors[:3]))
    views, dims, missing = _views(doc, scope, allow_missing=allow_missing)
    if digest != _fingerprint(path).hex():
        raise ValueError("复读期间局部 DXF 发生变化，请重新试画。")
    return {
        "format": "DXF",
        "sha256": digest,
        "unit": "mm",
        "tolerance_mm": TOLERANCE,
        "matches": not missing,
        "missing_dimensions": missing,
        "view_count": views,
        "dimensions": dims,
        "cut_items": len(formulas.parts),
        "measured_pieces": len(measured.contours),
        "cabinet_solids": len(formulas.model.solids),
        "dwg_checked": False,
    }


def refine_staged_sample(scope, path):
    """仅用于本次尚未发布的试画。只有真实几何全符、标注为严格子集时允许重建。"""
    from .cad import create_dxf

    initial = _measure(scope, path, allow_missing=True)
    missing = initial["missing_dimensions"]
    if missing:
        fixed = path.with_name("重建标注.dxf")
        create_dxf(scope, fixed, sample=True)
        verified = review_sample_dxf(scope, fixed)
        if verified["dimensions"] != initial["dimensions"] + missing:
            raise ValueError("补全后标注数量不符，请核对图面。")
        if _fingerprint(path).hex() != initial["sha256"]:
            raise ValueError("补全时试画发生变化。")
        fixed.replace(path)
    return {
        "first_sha256": initial["sha256"],
        "initial_dimensions": initial["dimensions"],
        "restored_dimensions": missing,
        "initial_matches": initial["matches"],
    }
