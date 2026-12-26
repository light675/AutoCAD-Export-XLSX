# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用切料表内实际三边试拼矩形柜箱。只假设方向和位置，不修剪原料或写回报价。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .cuts import Case
from .math3d import ZERO
from .model import Assembly, Bounds, Panel

JOINTS = {
    "inside": "侧板包顶底",
    "bottom": "底板包侧板",
    "top": "顶板包侧板",
    "both": "顶底包侧板",
}


def recommend(case: Case) -> str:
    """仅当跨宽差与左右板厚之和相符时优先混合接法，等宽时仍需人工确认。"""
    diff = case.top.span - case.bottom.span
    side_sum = case.left.thickness + case.right.thickness
    if abs(abs(diff) - side_sum) <= min(2, 0.1 * side_sum):
        return "top" if diff > 0 else "bottom"
    return "inside"


def row_list(rows):
    return "、".join(map(str, sorted(set(rows))))


@dataclass(frozen=True)
class Trial:
    case: Case
    joint: str
    width_gap: float
    height_gap: float
    depth_gap: float
    assembly: Assembly
    omitted: tuple[int, ...]
    warnings: tuple[str, ...]

    @property
    def dimensions(self):
        return next(iter(self.assembly.limits.values())).size

    def record(self):
        w, d, h = self.dimensions
        return {
            "图框 / 柜号": self.case.frame,
            "部件编号": self.case.code,
            "核对重点": "；".join(self.warnings) or "核对接法和层位",
            "假设接法": JOINTS[self.joint],
            "参考宽×深×高(mm)": f"{w:g} × {d:g} × {h:g}",
            "净宽差(mm)": self.width_gap,
            "侧高差(mm)": self.height_gap,
            "深度差(mm)": self.depth_gap,
            "试拼件数": len(self.assembly.panels),
            "框架报价行": row_list(c.row for c in self.case.core),
            "待核报价行": row_list(self.case.pending),
            "未拼报价行": row_list(self.omitted),
        }


def _near(cut, target, depth):
    # 寻找与安装跨度最吻合的方向。深度差仅用于打破平局，允许层板主动后退。
    fitted = min(cut.poses(), key=lambda p: (abs(p.span - target), abs(p.depth - depth)))
    if abs(fitted.span - target) > max(10, min(30, target * 0.05)) or fitted.depth > depth + 10:
        return None
    return fitted


def _bay(name, count):
    if count == 1:
        return 0
    if "左" in name and "右" not in name:
        return 0
    if "右" in name and "左" not in name:
        return count - 1
    return None


def _insert(case, clear_w, clear_h, depth, x, z, add, skip, warnings, notes):
    parts = defaultdict(list)
    for p in case.others:
        parts[p.kind].append(p)
    runners = []
    for raw in parts["divider"]:
        cut = _near(raw, clear_h, depth)
        if cut is not None:
            runners.append(cut)
        else:
            skip(raw, "隔板尺寸与假定净高或深度不匹配")
    bay_count = len(runners) + 1
    bay_width = (clear_w - sum(d.thickness for d in runners)) / bay_count
    if bay_width <= 0:
        for cut in runners:
            skip(cut, "竖隔板占满净宽，未留出可用空间")
        for cut in parts["shelf"]:
            skip(cut, "无法确认格宽")
        warnings.append("竖隔板占满净宽")
        return
    starts = [x]
    for divider in runners:
        position = starts[-1] + bay_width
        add(divider, position, z, (divider.thickness, divider.depth, divider.span))
        starts.append(position + divider.thickness)
    if runners:
        notes.append(f"假设 {len(runners)} 块竖隔板等距，单格净宽 {bay_width:g} mm。")
    shelves = defaultdict(list)
    undecided = []
    for raw in parts["shelf"]:
        cut = _near(raw, bay_width, depth)
        if cut is None:
            skip(raw, "层板宽度或深度与假定柜格不符")
            continue
        bay = _bay(cut.name, bay_count)
        if bay is None:
            undecided.append(cut)
        else:
            shelves[bay].append(cut)
    if undecided:
        equal_set = len({(c.span, c.depth, c.thickness) for c in undecided}) == 1
        if equal_set and len(undecided) % bay_count == 0 and not shelves:
            for i, cut in enumerate(undecided):
                shelves[i % bay_count].append(cut)
            notes.append("无左右标记的同尺寸层板等分至各柜格。")
        else:
            for cut in undecided:
                skip(cut, "柜格不唯一且没有明确的左右标记")
    for bay, items in shelves.items():
        gap = (clear_h - sum(p.thickness for p in items)) / (len(items) + 1)
        if gap <= 0:
            for p in items:
                skip(p, "层板总厚度超过净高或无可用层间距")
            warnings.append("层板总厚度占满净高")
            continue
        shelf_z = z
        for p in items:
            shelf_z += gap
            add(p, starts[bay] + (bay_width - p.span) / 2, shelf_z, (p.span, p.depth, p.thickness))
            shelf_z += p.thickness
    if shelves:
        notes.append("各格内层板按表中顺序由下至上等距放置，实际层位、榫槽和托件需核对。")


def _overlay(parts, w, h, skip):
    if len(parts) == 1:
        raw = parts[0]
        for p in raw.poses():
            if abs(p.span - w) <= 1 and abs(p.depth - h) <= 1:
                return p
    for p in parts:
        skip(p, "拼接或嵌槽尺寸不明，未按整块外贴背板计算")
    return None


def fit(case: Case, joint: str | None = None, *, rear=True) -> Trial:
    """以底板和左侧板为定位基准。相对两板不等长时保留尺寸差，避免吸附后掩盖问题。"""
    if joint is None:
        joint = recommend(case)
    if joint not in JOINTS:
        raise ValueError("请指定侧包顶底、单端外包或顶底外包。")
    lft, rgt, top, bottom = case.core
    thickness = lft.thickness + rgt.thickness
    over_top = joint in ("top", "both")
    over_bottom = joint in ("bottom", "both")
    inner = bottom.span - (thickness if over_bottom else 0)
    w = inner + thickness
    h = lft.span + (top.thickness if over_top else 0) + (bottom.thickness if over_bottom else 0)
    clear_h = h - top.thickness - bottom.thickness
    if min(inner, clear_h) <= 0:
        raise ValueError("当前接法无法容纳四块框架板，请更换接法或检查原尺寸。")
    d = max(p.depth for p in case.core)
    group = case.label
    notes = [
        f"{JOINTS[joint]}，按底板定宽、左侧定高、最大框架板深定深，"
        + ("后沿对齐。" if rear else "前沿对齐。")
        + "板件编号 R行号-件次 对应内部报价表，全部保留切料尺寸。"
    ]
    if case.note:
        notes.append(case.note)
    if case.pending:
        notes.append(f"含待核数据。报价行 {row_list(case.pending)} 仍需人工确认，试拼不改变计价。")
    if case.skipped:
        notes.append(f"非矩形、非柜箱构件或数据不全，跳过报价行 {row_list(case.skipped)}。")
    if top.span == bottom.span:
        notes.append("顶底同宽时无法仅凭切料确定内嵌或外包，可切换接法比较。")
    gaps = (
        abs((top.span - (thickness if over_top else 0)) - inner),
        abs(lft.span - rgt.span),
        d - min(p.depth for p in case.core),
    )
    warnings = []
    if gaps[0] > 1:
        warnings.append(f"顶底净宽差 {gaps[0]:g} mm")
    if gaps[1] > 1:
        warnings.append(f"两侧高度差 {gaps[1]:g} mm")
    if gaps[2] > 1:
        notes.append(f"框架最大与最小进深相差 {gaps[2]:g} mm，请核对退位或出挑。")
    if case.note:
        warnings.append("同框多编号，核实归属")
    omitted = defaultdict(set)

    def skip(p, why):
        omitted[why].add(p.row)

    back = _overlay([cut for cut in case.others if cut.kind == "back"], w, h, skip)
    for p in case.others:
        if p.kind == "door":
            skip(p, "未指定盖位、铰链及门缝，未试拼门板")
    panels = []
    turned = set()

    def add(p, x, z, size, *, y=None):
        if p.swapped:
            turned.add(p.row)
        origin = (x, (d - size[1] if rear else 0) if y is None else y, z)
        panels.append(
            Panel.from_min(
                p.key,
                p.name,
                origin,
                size,
                role=p.kind,
                group=group,
                source=f"切料试拼 · 报价行 {p.row} 第 {p.index} 件 · {group}",
            )
        )

    side_z = bottom.thickness if over_bottom else 0
    add(lft, 0, side_z, (lft.thickness, lft.depth, lft.span))
    add(rgt, w - rgt.thickness, side_z, (rgt.thickness, rgt.depth, rgt.span))
    add(bottom, 0 if over_bottom else lft.thickness, 0, (bottom.span, bottom.depth, bottom.thickness))
    add(top, 0 if over_top else lft.thickness, h - top.thickness, (top.span, top.depth, top.thickness))
    _insert(case, inner, clear_h, d, lft.thickness, bottom.thickness, add, skip, warnings, notes)
    if back:
        add(back, 0, 0, (back.span, back.thickness, back.depth), y=d)
        notes.append("只有与柜箱宽高一致的单块背板按外贴放置。")
    if turned:
        notes.append(f"长宽对调后试拼的报价行 {row_list(turned)}。请核对纹理方向。")
    ignored = set(case.skipped)
    for reason, rows in omitted.items():
        notes.append(f"{reason}。报价行 {row_list(rows)}。")
        ignored.update(rows)
    if warnings:
        notes.insert(1, "；".join(warnings) + "。需结合安装位置、开槽与工艺判断。")
    bounds = Bounds(ZERO, (w, d + (back.thickness if back else 0), h))
    model = Assembly(panels, {group: bounds}, "二维切料试拼", notes, inferred=True)
    model.validate()
    return Trial(case, joint, *gaps, model, tuple(sorted(ignored)), tuple(warnings))


def attach_trials(tables, lines, add):
    """记录可能接法，不改原明细的处理状态。仅显式选择后才能加载三维试拼。"""
    from .cuts import cases

    tables.fit_summary.clear()
    tables.fit_cases.clear()
    for candidate in cases(lines):
        first = lines[candidate.left.row - 10].source
        try:
            trial = fit(candidate)
        except ValueError as exc:
            add("低-试拼条件", "柜体试拼条件不足", str(exc), obj=candidate.label, source=first)
            continue
        tables.fit_cases.append(candidate)
        tables.fit_summary.append(trial.record())
        if trial.warnings:
            explanation = f"假设{JOINTS[trial.joint]}，" + "；".join(trial.warnings)
            add(
                "中-柜体试拼",
                "切料尺寸或归组待核",
                explanation + "。请结合开槽、盖位和图框核对，未改动计价。",
                obj=candidate.label,
                source=first,
                raw="框架报价行 " + row_list(p.row for p in candidate.core),
            )
