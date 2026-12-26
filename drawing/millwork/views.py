# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""DWG、DXF 和校样 PDF 的共用视图，按真实毫米描述。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .geometry import EPS, Rect, outline
from .plan import Plan, Unit, fmt

# 颜色分别为 CAD 索引、打印线色和打印填色。
PENS = {
    "WALL": (7, "273C50", "FFFFFF"),
    "BODY": (4, "205277", "DBE8F1"),
    "DOOR": (3, "11605B", "E6F3EE"),
    "HINGE": (94, "4F928F", "FFFFFF"),
    "TRIM": (30, "955124", "ECD6B5"),
    "LINING": (42, "875F3D", "FCF3E5"),
    "CLAD": (151, "477297", "F1F5F9"),
    "VOID": (1, "AC3B33", "FBE9E6"),
}


@dataclass(frozen=True)
class Mark:
    box: Rect
    pen: str
    text: str = ""
    hinge: str = ""


@dataclass
class View:
    title: str
    w: float
    h: float
    marks: list[Mark] = field(default_factory=list)
    x_ticks: set = field(default_factory=set)
    z_ticks: set = field(default_factory=set)

    def ticks(self, x_axis=True):
        edge = self.w if x_axis else self.h
        raw = self.x_ticks if x_axis else self.z_ticks
        stops = [0]
        for value in sorted(raw):
            if min(value - stops[-1], edge - value) >= max(self.w, self.h) * 0.055:
                stops.append(value)
        return stops + [edge] if len(stops) > 1 else []

    def edges(self, mark: Mark):
        b = mark.box
        if mark.hinge:
            left = mark.hinge == "left"
            latch, axis = (b.right, b.x) if left else (b.x, b.right)
            yield (latch, b.z), (axis, b.center[1])
            yield (axis, b.center[1]), (latch, b.top)
        if mark.pen == "VOID":
            yield (b.x, b.z), (b.right, b.top)
            yield (b.x, b.top), (b.right, b.z)


def _pen(pos):
    if pos.kind in ("header", "jamb"):
        return "TRIM" if pos.offset == 0 else "LINING"
    return {"cladding": "CLAD", "door": "DOOR"}.get(pos.kind, "BODY")


def _front(view, u, dx, dz, *, inside=False, show_codes=True):
    doors = any(pos.kind == "door" for pos in u.positions)
    for pos in u.positions:
        if u.section == "cabinets":
            if inside and pos.kind in ("door", "back"):
                continue
            if not inside and (pos.kind == "back" or doors and pos.kind != "door"):
                continue
        if u.section == "casings" and pos.offset > u.row["trim_thickness"]:
            continue
        b = pos.box.move(dx, dz)
        text = pos.code if show_codes else ""
        view.marks.append(Mark(b, _pen(pos), text, pos.hinge))
        if u.section == "cabinets" and pos.kind in ("divider", "door", "shelf") or u.section == "cladding":
            view.x_ticks.add(b.x)
            view.z_ticks.add(b.z)


def overview(plan: Plan, wall):
    label = wall["id"] + "  " + wall["room"] + "  " + wall["face"]
    view = View(label, wall["width"], wall["height"])
    for u in plan.units:
        if u.wall != wall["id"]:
            continue
        _front(view, u, 0, 0, show_codes=False)
        view.x_ticks.update([u.box.x, u.box.right])
        view.z_ticks.update([u.box.z, u.box.top])
    for r in plan.brief.data["obstacles"]:
        if r["wall"] == wall["id"]:
            view.marks.append(Mark(outline({**r, "margin": 0}), "VOID", r["id"]))
    return view


def _section(u: Unit, top):
    """剖切经过板件内部。避开正好穿过中隔板或层板的中心线。"""
    r = u.row
    total = r["depth"] + (r["trim_thickness"] * (1 + (r["faces"] == "双面")) if u.section == "casings" else 0)
    view = View("水平剖面" if top else "侧剖面", u.box.w if top else total, total if top else u.box.h)
    cut = (
        (
            r["thickness"] + (u.box.h - (r["shelves"] + 2) * r["thickness"]) / (r["shelves"] + 1) * 0.5
            if top
            else r["thickness"] + (u.box.w - (r["dividers"] + 2) * r["thickness"]) / (r["dividers"] + 1) * 0.5
        )
        if u.section == "cabinets"
        else u.box.h / 2
    )
    for pos in u.positions:
        b = pos.box.move(-u.box.x, -u.box.z)
        if top and b.z - EPS < cut < b.top + EPS:
            rect = Rect(b.x, pos.offset, b.w, pos.depth)
        elif not top and b.x - EPS < cut < b.right + EPS:
            rect = Rect(pos.offset, b.z, pos.depth, b.h)
        else:
            continue
        view.marks.append(Mark(rect, _pen(pos), pos.code))
    return view


def details(u: Unit):
    front = View("正立面", u.box.w, u.box.h)
    _front(front, u, -u.box.x, -u.box.z)
    views = [front]
    if u.section == "cabinets":
        if u.row["doors"]:
            inner = View("去门立面", u.box.w, u.box.h)
            _front(inner, u, -u.box.x, -u.box.z, inside=True)
            views.append(inner)
        views.append(_section(u, False))
    if u.section != "cladding":
        views.append(_section(u, True))
    return views


def locate(u):
    r = u.row
    return f"{u.wall}    X {fmt(r['x'])}    Z {fmt(r.get('z', 0))}    {u.summary}"


def sheet_lines(plan):
    return [p.owner + "  " + p.formula for p in plan.pieces]
