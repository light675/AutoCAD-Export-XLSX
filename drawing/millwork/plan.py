# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把完整且可检查的需求书拆成定位、下料清单和三维柜体。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from drawing.assemblies import check_model
from drawing.cabinet.checks import Report
from drawing.cabinet.layout import Design, build
from drawing.cabinet.model import ROLES

from .brief import Brief, Issue, read
from .fields import INDEX
from .geometry import EPS, Rect, outline, split_panels
from .inspection import MAX_CUTS, Measure, Reading


def fmt(n):
    return f"{n:.3f}".rstrip("0").rstrip(".")


@dataclass(frozen=True)
class Piece:
    measure: Measure
    owner: str
    wall: str
    material: str
    grain: str

    @property
    def code(self):
        return self.measure.code

    @property
    def formula(self):
        m = self.measure
        return f"{m.code} {m.name} {'×'.join(map(fmt, m.size))}={m.quantity}"


@dataclass(frozen=True)
class Position:
    code: str
    box: Rect
    kind: str
    depth: float
    offset: float = 0
    hinge: str = ""


@dataclass
class Unit:
    section: str
    row: dict
    box: Rect
    positions: list[Position] = field(default_factory=list)
    structure: Report | None = None

    @property
    def key(self):
        return self.row["id"]

    @property
    def title(self):
        return self.key + " " + INDEX[self.section].title

    @property
    def wall(self):
        return self.row["wall"]

    @property
    def summary(self):
        row = self.row
        if self.section == "cladding":
            return f"{row['pieces']} 格  缝 {fmt(row['gap'])}  {row['grain']}  {row['cutouts']}"
        if self.section == "casings":
            return f"毛洞 {fmt(row['width'])} × {fmt(row['height'])}  {row['faces']}  {row['joint']}  {row['swing']}"
        return f"深 {fmt(row['depth'])}  {row['dividers'] + 1} 格  每格 {row['shelves']} 层板  {row['doors']} 扇门"


@dataclass
class Plan:
    brief: Brief
    units: list[Unit] = field(default_factory=list)
    pieces: list[Piece] = field(default_factory=list)
    count: int = 0
    colors: dict[str, int] = field(default_factory=dict)
    _by_size: dict = field(default_factory=dict, init=False, repr=False)

    @property
    def walls(self):
        return {w["id"]: w for w in self.brief.data["walls"] if "id" in w}

    @property
    def project(self):
        return self.brief.data["project"]

    def over_stock(self) -> set[str]:
        """纹理已指定的板件不可旋转装板。出图警告与报价待核使用同一规则。"""
        a, b = self.project["stock_length"], self.project["stock_width"]
        result = set()
        for item in self.pieces:
            length, width, _ = item.measure.size
            aligned = length <= a and width <= b
            rotated = item.grain in ("不限", "未指定") and length <= b and width <= a
            if not (aligned or rotated):
                result.add(item.code)
        return result

    def expected(self):
        return Reading([p.measure for p in self.pieces])

    def summary(self):
        return {
            **self.brief.summary(),
            "cut_items": len(self.pieces),
            "total_pieces": self.count,
            "components": [
                {"id": u.key, "wall": u.wall, "type": u.section, "pieces": len(u.positions)}
                for u in self.units
            ],
        }

    def sample(self, owner: str):
        """试样保留整套图的编号。单一构件只展示部分板件。"""
        self.brief.require()
        unit = next((u for u in self.units if u.key == owner), None)
        if not unit:
            raise ValueError("请选择一个有效的构件编号进行试画。")
        items = unit.positions
        if len(self.units) == 1 and len(items) > 1:
            items = items[: max(1, min(4, len(items) // 2))]
        codes = [p.code for p in items]
        parts = [
            replace(p, measure=replace(p.measure, quantity=codes.count(p.code)))
            for p in self.pieces
            if p.code in codes
        ]
        return Plan(self.brief, [replace(unit, positions=items)], parts, len(items), self.colors.copy())

    def problem(self, key, message, level="冲突"):
        self.brief.issues.append(Issue(key, message, level))

    def add(self, unit, box, kind, name, dims, depth, offset=0, hinge=""):
        if self.count >= MAX_CUTS:
            raise ValueError(f"一次最多生成 {MAX_CUTS} 件，请分批出图。")
        size = tuple(round(v, 3) for v in dims)
        if min(size) < 0.001:
            raise ValueError("板件尺寸不足 0.001 毫米。")
        # 只合并同一构件内同名同规格的板件，保留每一块的位置。
        key = (unit.key, name, size)
        if key in self._by_size:
            i = self._by_size[key]
            p = self.pieces[i]
            code = p.code
            self.pieces[i] = replace(p, measure=replace(p.measure, quantity=p.measure.quantity + 1))
        else:
            self._by_size[key] = len(self.pieces)
            code = f"G{len(self.pieces) + 1:04d}"
            measure = Measure(code, name, *size, 1)
            grain = unit.row.get("grain", "未指定")
            self.pieces.append(Piece(measure, unit.key, unit.wall, unit.row["material"], grain))
        unit.positions.append(Position(code, box, kind, depth, offset, hinge))
        self.count += 1


def _cabinet(plan: Plan, unit: Unit):
    r = unit.row
    design = Design(group=unit.key, **{k: r[k] for k in Design.__dataclass_fields__ if k != "group"})
    design.validate()
    if bool(design.doors) != (r["hinge"] != "无"):
        raise ValueError("有柜门时必须指定第一扇铰链方向，无门时请选“无”。")
    assembly = build(design, source="全屋木作需求书")
    if len(assembly.panels) + plan.count > MAX_CUTS:
        raise ValueError(f"总数超过 {MAX_CUTS} 件，请分批出图。")
    if r["hinge"] == "右":
        assembly.panels = [
            replace(p, hinge="right" if p.hinge == "left" else "left") if p.hinge else p
            for p in assembly.panels
        ]
    front = max((p.size[0] for p in assembly.panels if p.kind == "door"), default=0) + design.depth
    if front > plan.walls[unit.wall]["clear_depth"] + EPS:
        raise ValueError(f"柜体含开启所需净空约 {fmt(front)} mm，超过前方可用深度。")
    unit.structure = check_model(assembly)
    for issue in unit.structure.findings:
        plan.problem(
            unit.key,
            unit.key + " " + issue.rule + "。" + issue.detail,
            "冲突" if issue.severity == "高" else "提示",
        )
    for p in assembly.panels:
        x, y, z = p.bounds.low
        w, d, h = p.size
        name = p.name if p.kind == "side" else ROLES[p.kind]
        if p.kind in ("side", "divider"):
            size = (h, d, w)
        elif p.kind in ("door", "back"):
            size = (h, w, d)
        else:
            size = (w, d, h)
        plan.add(unit, Rect(r["x"] + x, r["z"] + z, w, h), p.kind, name, size, d, y, p.hinge)


def _casing(plan: Plan, unit: Unit):
    r = unit.row
    w, h, x = r["width"], r["height"], r["x"]
    gap, t, depth = r["gap"], r["lining"], r["depth"]
    trim, thick = r["trim"], r["trim_thickness"]
    top = r["joint"] == "顶压侧"
    inner_w, inner_h = w - 2 * gap, h - gap
    if inner_w <= 2 * t + EPS or inner_h <= t + EPS:
        raise ValueError("门套筒子板和安装缝占满毛洞。")

    def frame(left, width, height, side, d, name, offset):
        side_h = height - side if top else height
        length = width if top else width - 2 * side
        for px in (left, left + width - side):
            plan.add(
                unit,
                Rect(px, 0, side, side_h),
                "jamb",
                name + "立板",
                (side_h, d, side) if name == "筒子" else (side_h, side, d),
                d,
                offset,
            )
        plan.add(
            unit,
            Rect(left if top else left + side, height - side, length, side),
            "header",
            name + "横板",
            (length, d, side) if name == "筒子" else (length, side, d),
            d,
            offset,
        )

    frame(x + gap, inner_w, inner_h, t, depth, "筒子", thick)
    frame(x - trim, w + 2 * trim, h + trim, trim, thick, "套线", 0)
    if r["faces"] == "双面":
        frame(x - trim, w + 2 * trim, h + trim, trim, thick, "套线", depth + thick)
    if r["swing"] != "无门扇":
        plan.problem(
            unit.key, unit.key + " 已标注门扇开启方向，门扇尺寸、铰链与扫掠净空仍需现场复核。", "提示"
        )


def _cladding(plan: Plan, unit: Unit, obstacles):
    r = unit.row
    panels = split_panels(r, obstacles, MAX_CUTS - plan.count)
    for box in panels:
        size = (box.h, box.w) if r["grain"] != "横纹" else (box.w, box.h)
        plan.add(unit, box, "cladding", "护墙板", (*size, r["thickness"]), r["thickness"])
    if any(min(p.w, p.h) < 50 for p in panels):
        plan.problem(unit.key, unit.key + " 拆分后有窄于 50 mm 的板件，请核对可加工性。", "提示")


def _locate(plan: Plan):
    reserved = {wall: [] for wall in plan.walls}
    for section in ("obstacles", "casings", "cabinets", "cladding"):
        for r in plan.brief.data[section]:
            wall = plan.walls[r["wall"]]
            box = outline(r)
            id_ = r["id"]
            outer = Rect(0, 0, wall["width"], wall["height"])
            if not outer.contains(outline({**r, "margin": 0})):
                plan.problem(id_, id_ + " 超出墙面 " + r["wall"] + " 的范围。请同时核对套线宽度。")
            if section == "obstacles":
                reserved[r["wall"]].append((id_, box))
                continue
            clashes = (
                [(u.key, u.box) for u in plan.units if u.wall == r["wall"] and u.section == section]
                if section == "cladding"
                else reserved[r["wall"]]
            )
            for name, other in clashes:
                common = box.common(other)
                if common:
                    plan.problem(id_, f"{id_} 与 {name} 重叠 {fmt(common.w)} × {fmt(common.h)} mm。")
            if section != "cladding":
                reserved[r["wall"]].append((id_, box))
            plan.units.append(Unit(section, r, box))
    return reserved


def plan_house(payload: dict) -> Plan:
    plan = Plan(read(payload))
    if not plan.brief.ready:
        return plan
    reserved = _locate(plan)
    if not plan.brief.ready:
        return plan
    for u in plan.units:
        try:
            if u.section == "cladding":
                _cladding(plan, u, reserved[u.wall])
            elif u.section == "casings":
                _casing(plan, u)
            else:
                _cabinet(plan, u)
        except ValueError as exc:
            plan.problem(u.key, f"{u.key}  {exc}")
    p = plan.project
    if p["measurement"] == "方案":
        plan.problem("project.measurement", "尺寸来自方案，生产前须复尺。", "提示")
    large = plan.over_stock()
    for item in plan.pieces:
        if item.code in large:
            plan.problem(
                item.code, f"{item.owner} 的 {item.code} 超出原板尺寸，需确认拼接、纹理或换板。", "提示"
            )
    return plan
