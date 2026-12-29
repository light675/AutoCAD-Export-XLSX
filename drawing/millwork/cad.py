# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""全屋木作新图。在一份可编辑的毫米制 CAD 中分区布置视图、清单、三维实体和测量轮廓。"""

from __future__ import annotations

from collections import defaultdict
from math import ceil, sqrt
from pathlib import Path

from ezdxf import new, zoom
from ezdxf.enums import TextEntityAlignment

from .geometry import Rect
from .plan import Plan
from .views import PENS, details, locate, overview

APP = "AX_WOOD_1"
STYLE = "AX-SANS"


class Sheet:
    def __init__(self):
        self.doc = new("R2018", units=4, setup=["linetypes"])
        self.doc.appids.add(APP)
        self.doc.styles.add(STYLE, font="msyh.ttc")
        self.doc.header["$MEASUREMENT"] = 1
        self.doc.header["$LUNITS"] = 2
        self.doc.header["$LUPREC"] = 3
        self.doc.header["$DIMZIN"] = 8
        for name, color in {"AX-" + k: v[0] for k, v in PENS.items()}.items():
            self.doc.layers.add(name, color=color)
        for name, color in {
            "AX-PART": 7,
            "AX-ID": 4,
            "AX-CUT": 3,
            "AX-TITLE": 2,
            "AX-TEXT": 7,
            "AX-DIM": 8,
            "图框": 5,
            "AX-3D": 5,
        }.items():
            self.doc.layers.add(name, color=color)
        self.m = self.doc.modelspace()

    def text(self, value, x, y, h, layer="AX-TEXT", *, center=False):
        # TEXT 的 %% 和字段控制符会改变渲染，项目名称按字面展示。
        value = str(value).replace("%%", "％％").replace("%<", "％＜").replace(">%", "＞％")
        t = self.m.add_text(value, dxfattribs=dict(layer=layer, height=h, style=STYLE))
        t.set_placement(
            (x, y), align=TextEntityAlignment.MIDDLE_CENTER if center else TextEntityAlignment.LEFT
        )
        if layer in ("AX-TEXT", "AX-TITLE", "AX-ID"):
            t.set_xdata(APP, [(1000, "NOTE")])
        return t

    def box(self, rect, layer, thickness=0):
        return self.m.add_lwpolyline(
            rect.corners, close=True, dxfattribs=dict(layer=layer, thickness=thickness)
        )

    def dims(self, v, x, y, s):
        for horizontal in (True, False):
            stops = v.ticks(horizontal)
            ranges = [(0, v.w if horizontal else v.h, 2 if stops else 1)]
            ranges.extend((a, b, 1) for a, b in zip(stops, stops[1:]))
            for lo, hi, track in ranges:
                start, end = ((x + lo, y), (x + hi, y)) if horizontal else ((x, y + lo), (x, y + hi))
                add = 6 * s * track
                base = (x, y - add) if horizontal else (x - add, y)
                scale = min(s, (hi - lo) / 9)
                dim = self.m.add_linear_dim(
                    base=base,
                    p1=start,
                    p2=end,
                    angle=0 if horizontal else 90,
                    dimstyle="Standard",
                    dxfattribs={"layer": "AX-DIM"},
                    override={
                        "dimtxt": scale,
                        "dimtxsty": STYLE,
                        "dimdec": 3,
                        "dimzin": 8,
                        "dimasz": 0.75 * scale,
                        "dimgap": 0.48 * scale,
                        "dimexo": 0.6 * scale,
                        "dimexe": scale,
                        "dimtad": 1,
                        "dimtih": 0,
                        "dimtoh": 0,
                    },
                )
                dim.render()

    def view(self, v, x, y, s):
        self.text(
            v.title[:64], x, y + v.h + 3 * s, min(2 * s, max(8, v.w / max(1, len(v.title)))), "AX-TITLE"
        )
        self.box(Rect(x, y, v.w, v.h), "AX-WALL")
        for mark in v.marks:
            b = mark.box.move(x, y)
            self.box(b, "AX-" + mark.pen)
            for start, end in v.edges(mark):
                self.m.add_line(
                    (start[0] + x, start[1] + y), (end[0] + x, end[1] + y), dxfattribs={"layer": "AX-HINGE"}
                )
            if mark.text:
                h = min(s, b.w / (1.1 * len(mark.text)), b.h * 0.45)
                if h >= max(3, s * 0.3):
                    self.text(mark.text, *b.center, h, center=True)
        self.dims(v, x, y, s)


def _solid(sheet, position, unit, x, y):
    """3D 实体与二维下料摊开图分开，保留柜号、用途与铰链，尺寸由实体本身决定。"""
    from drawing.cabinet.acis_writer import write_box

    b = position.box.move(x - unit.box.x, -unit.box.z)
    center = (b.center[0], y + position.offset + position.depth / 2, b.center[1])
    ent = sheet.m.add_3dsolid(
        dxfattribs={"layer": "AX-3D", "color": PENS["DOOR" if position.kind == "door" else "BODY"][0]}
    )
    write_box(ent, center, (b.w, position.depth, b.h))
    ent.set_xdata(
        APP, [(1000, s) for s in ("ASSEMBLY", unit.key, position.code, position.kind, position.hinge or "-")]
    )


def _views(sheet, plan, sample):
    walls = {u.wall for u in plan.units}
    y = 0
    top = 0
    left = 0
    if not sample:
        for w in plan.walls.values():
            if w["id"] in walls:
                v = overview(plan, w)
                s = max(12, max(v.w, v.h) / 145)
                sheet.view(v, left, y, s)
                left += v.w + max(1300, 28 * s)
                top = max(top, v.h + max(300, 8 * s))
    title = "构件试样" if sample else "全屋木作"
    sheet.text(
        f"{title}    {plan.project['title'][:40]}    {plan.project['revision'][:20]}    单位 mm",
        0,
        top + 260,
        96,
        "AX-TITLE",
    )
    sheet.text(
        "图纸供复核    下料前核实现场、工艺与五金    详图在下方    清单及实测区在右侧", 0, top + 80, 46
    )
    right = max(left, 10500)
    cursor = 0
    height = 0
    y = -max(1500, top * 0.27)
    for n, u in enumerate(plan.units):
        views = details(u)
        s = max(10, max(max(v.w, v.h) for v in views) / 130)
        width = max(sum(v.w + 26 * s for v in views), 90 * s)
        h = max(v.h for v in views)
        if cursor and cursor + width > max(24500, left * 1.35):
            y -= height
            height = 0
            cursor = 0
        sheet.text(f"{n + 1:02d}    {u.title}", cursor, y, 2.4 * s, "AX-TITLE")
        sheet.text(locate(u), cursor, y - 4 * s, 1.2 * s)
        sheet.text(u.row["material"][:48], cursor, y - 7 * s, 1.2 * s)
        x = cursor
        for view in views:
            sheet.view(view, x, y - h - 16 * s, s)
            x += view.w + 26 * s
        if u.section == "cabinets":
            # 实体在单独一区，便于切换三维视点。
            base = y - h - u.row["depth"] - 42 * s
            sheet.text("三维装配   " + u.key, cursor, base - 3 * s, 1.6 * s, "AX-TITLE")
            for pos in u.positions:
                _solid(sheet, pos, u, cursor, base)
            h += u.row["depth"] + 18 * s
        right = max(right, cursor + width)
        cursor += width
        height = max(height, h + 58 * s)
    return right + 1200, top


def _schedule(sheet, plan, x, y):
    """清单文字按构件放入图框，既有图纸导出器可再次独立读取。"""
    groups = defaultdict(list)
    for p in plan.pieces:
        groups[p.owner].append(p)
    y0 = y
    sheet.text("下料公式    长 × 宽 × 厚 = 件数", x, y0 + 260, 72, "AX-TITLE")
    cabinets = {u.key for u in plan.units if u.section == "cabinets"}
    for owner, pieces in groups.items():
        for n in range(0, len(pieces), 30):
            rows = pieces[n : n + 30]
            h = 100 + len(rows) * 82
            if y - h < y0 - 12200:
                x += 2800
                y = y0
            sheet.text(owner + "    " + rows[0].wall, x, y + 50, 44, "AX-TITLE")
            sheet.box(Rect(x, y - h, 2250, h), "图框")
            for i, p in enumerate(rows):
                line = sheet.text(p.formula, x + 64, y - 112 - i * 82, 36, "AX-PART")
                if owner in cabinets:
                    line.set_xdata(APP, [(1000, "CABINET"), (1000, owner)])
            y -= h + 330
    return x + 3100


def _flat(sheet, plan, x0, y0):
    """逐件画实长、实宽和挤出厚度。身份层只有编号和名称，实测时不使用下料公式。"""
    width = max(
        4600,
        max(p.measure.length for p in plan.pieces),
        sqrt(
            sum((p.measure.length + 120) * (p.measure.width + 120) * p.measure.quantity for p in plan.pieces)
        ),
    )
    sheet.text("板件实测区    每个闭合轮廓表示一件    非排版优化", x0, y0 + 260, 72, "AX-TITLE")
    x, y, h = x0, y0, 0
    for item in plan.pieces:
        p = item.measure
        for _ in range(p.quantity):
            if x > x0 and x + p.length > x0 + ceil(width):
                x, y, h = x0, y - h - 140, 0
            b = Rect(x, y - p.width, p.length, p.width)
            ent = sheet.box(b, "AX-CUT", p.thickness)
            ent.set_xdata(APP, [(1000, "FLAT")])
            label = p.code + " " + p.name
            th = min(36, p.length / (1.4 * len(label)), p.width * 0.36)
            sheet.text(label, b.x + b.w * 0.12, b.z + b.h * 0.42, th, "AX-ID")
            x += p.length + 120
            h = max(h, p.width)


def create_dxf(plan: Plan, path: Path, *, sample=False):
    plan.brief.require()
    if not plan.pieces or path.suffix.lower() != ".dxf":
        raise ValueError("需要有效板件和 DXF 文件名。")
    sheet = Sheet()
    for layer, color in plan.colors.items():
        sheet.doc.layers.get(layer).color = color
    x, top = _views(sheet, plan, sample)
    x = _schedule(sheet, plan, x, top)
    _flat(sheet, plan, x, top)
    zoom.extents(sheet.m, factor=1.08)
    with path.open("xt", encoding="utf-8", errors="dxfreplace") as stream:
        sheet.doc.write(stream)
    return path
