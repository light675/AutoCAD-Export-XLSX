# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""柜体几何规则。报告可量测的干涉、边界、支承关系和需人工复核的装配假设。"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

from .geometry import Patch, candidates, coincident, contact_patch, separation
from .math3d import EPS, Vector, dot, mul, sub
from .model import Assembly, Bounds, Panel
from .swing import sweep

MAX_PAIRS = 1_000_000
MAX_FINDINGS = 10000


@dataclass(frozen=True)
class Options:
    tolerance: float = 0.2
    joint_gap: float = 0.6
    max_span: float = 900.0
    door_gap: float = 1.5
    min_contact: float = 10.0
    swing: bool = True
    max_opening: float = 90.0

    def __post_init__(self):
        for key, value in (
            ("穿入公差", self.tolerance),
            ("接触间隙", self.joint_gap),
            ("层板参考跨度", self.max_span),
            ("门缝参考值", self.door_gap),
            ("接触面积下限", self.min_contact),
        ):
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1e7:
                raise ValueError(f"{key}应为有限的非负数。")
        if type(self.max_opening) not in (int, float) or not 1 <= self.max_opening <= 180:
            raise ValueError("开门终点应在 1° 到 180° 之间。")
        if not isinstance(self.swing, bool):
            raise ValueError("开门检查选项必须为布尔值。")


@dataclass(frozen=True)
class Finding:
    severity: str
    rule: str
    group: str
    parts: tuple[str, ...]
    detail: str
    value: float | None = None
    unit: str = "mm"


@dataclass(frozen=True)
class Travel:
    group: str
    door: str
    hinge: str
    limit: float
    status: str
    obstacle: str = ""
    entry: float | None = None
    exit: float | None = None
    witness: float | None = None
    depth: float | None = None
    uncertain: int = 0


@dataclass(frozen=True)
class Joint:
    group: str
    a: str
    b: str
    gap: float
    normal: Vector
    patch: Patch

    def normal_from(self, code):
        return self.normal if self.a == code else mul(self.normal, -1.0)


@dataclass
class Report:
    assembly: Assembly
    options: Options
    findings: list[Finding] = field(default_factory=list)
    joints: list[Joint] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    pairs: int = 0
    travel: list[Travel] = field(default_factory=list)

    def issue(self, severity, title, panel: Panel, detail, other: Panel | None = None, value=None, unit="mm"):
        codes = (panel.code, other.code) if other else (panel.code,)
        if len(self.findings) >= MAX_FINDINGS:
            raise ValueError("柜体异常超过 10000 条，请检查单位、坐标或拆分柜体后重试。")
        self.findings.append(Finding(severity, title, panel.group, codes, detail, value, unit))


def check_assembly(assembly: Assembly, options: Options | None = None) -> Report:
    assembly.validate()
    report = Report(assembly, options or Options(), notes=list(assembly.notes))
    if assembly.inferred:
        report.notes.append("按外廓和输入参数推演，仅代表当前假设。更换实际尺寸和位置后再复核。")
    if not assembly.limits or len(assembly.limits) < len(assembly.groups()):
        report.notes.append("未指定外廓的柜组跳过越界检查，以组内最低板件为参考底面。")
    for group, panels in assembly.groups().items():
        _check_group(panels, assembly.limits.get(group), report)
    report.findings.sort(key=lambda r: ({"高": 0, "中": 1, "提示": 2}[r.severity], r.group, r.parts, r.rule))
    return report


def _check_group(panels: list[Panel], limits: Bounds | None, report: Report):
    opt = report.options
    base = [p for p in panels if p.kind != "door"]
    floor = limits.low[2] if limits else min(p.bounds.low[2] for p in (base or panels))
    edges = defaultdict(list)
    supports = defaultdict(list)
    doors = []
    excluded = set()
    if len(panels) == 1:
        report.issue("提示", "仅有单件", panels[0], "缺少相邻板件，无法判断完整装配关系。")
    for p in panels:
        if limits:
            _bounds(p, limits, report)
        if p.kind == "door":
            doors.append(p)
    for a, b in candidates(panels, max(opt.joint_gap, opt.door_gap, opt.tolerance)):
        report.pairs += 1
        if report.pairs > MAX_PAIRS:
            raise ValueError("板件过于密集。请检查坐标是否重叠，或按柜体拆分后再试。")
        gap = separation(a, b)
        distance = gap.distance
        if distance < -opt.tolerance - EPS:
            if coincident(a, b):
                excluded.add(b.code)
                report.issue("高", "重合板件", a, "两个编号占用相同空间，请核对是否重复导入。", b)
            else:
                report.issue(
                    "高",
                    "板件干涉",
                    a,
                    f"最小平移穿入量 {-distance:.3f} mm，超过公差 {opt.tolerance:g} mm。请核查开槽或板位。",
                    b,
                    -distance,
                )
            continue
        if distance > max(opt.joint_gap, opt.door_gap) + EPS:
            continue
        patch = contact_patch(a, b, gap)
        if patch is None or patch.area < opt.min_contact:
            continue
        if "door" in (a.kind, b.kind):
            if (
                a.kind == b.kind
                and distance < opt.door_gap - EPS
                and all(abs(dot(gap.normal, p.axes[1])) < 0.5 for p in (a, b))
            ):
                report.issue(
                    "中",
                    "门缝偏小",
                    a,
                    f"测得门缝 {distance:.3f} mm，小于当前参考值 {opt.door_gap:g} mm。",
                    b,
                    distance,
                )
            continue
        if distance <= opt.joint_gap + EPS:
            joint = Joint(a.group, a.code, b.code, distance, gap.normal, patch)
            report.joints.append(joint)
            edges[a.code].append(b.code)
            edges[b.code].append(a.code)
            supports[a.code].append((joint, b))
            supports[b.code].append((joint, a))
    if report.assembly.inferred:
        _frame_joints(base, edges, report)
    _connectivity(base, edges, excluded, floor, report)
    for p in base:
        if p.kind == "shelf" and p.code not in excluded:
            _shelf(p, supports[p.code], report)
    if doors:
        _doors(doors, panels, report)


def _frame_joints(panels, edges, report):
    """矩形推演柜的顶底预期分别接触左右两侧。仅连通一侧时，连接图仍可能整体连通。"""
    sides = [p for p in panels if p.kind == "side"]
    caps = [p for p in panels if p.kind in ("top", "bottom")]
    if len(sides) != 2 or len(caps) != 2 or caps[0].kind == caps[1].kind:
        return
    for cap in caps:
        for side in sides:
            if side.code in edges[cap.code]:
                continue
            gap = separation(cap, side).distance
            if gap > report.options.joint_gap + EPS:
                report.issue(
                    "中",
                    "框架未接合",
                    cap,
                    f"框架板在分离轴上的间隙为 {gap:.3f} mm，超过接触阈值。请核对板长、盖位和榫接方式。",
                    side,
                    gap,
                )


def _doors(doors, panels, report):
    opt = report.options
    count = sum(bool(p.hinge) for p in doors)
    if not opt.swing:
        report.notes.append(f"{doors[0].group} 的开门检查已关闭。")
    elif count:
        report.notes.append(
            f"{doors[0].group} 有 {count} 扇门指定铰链。按门正面边缘为轴逐扇检查到 {opt.max_opening:g}°，其他板件静止。每扇列出先遇到的一件障碍物。"
        )
    if opt.swing and count < len(doors):
        report.notes.append(
            f"{doors[0].group} 另有 {len(doors) - count} 扇门缺少左右铰链信息，未检查开启路径。"
        )
    tilted = False
    for door in doors:
        key = (door.group, door.code, door.hinge, opt.max_opening)
        if not opt.swing or not door.hinge:
            report.travel.append(Travel(*key, "未启用" if not opt.swing else "未指定铰链"))
            continue
        try:
            result = sweep(door, panels, opt.tolerance, opt.max_opening)
        except ValueError as exc:
            report.issue("提示", "铰轴未确定", door, str(exc))
            report.travel.append(Travel(*key, "铰轴未确定"))
            continue
        tilted |= bool(result.oblique)
        if result.uncertain:
            report.issue(
                "提示",
                "开门路径待核",
                door,
                f"{result.uncertain} 个障碍物存在未决角度区间，请结合实际铰链复核。",
            )
        hit = result.hit
        if hit:
            if hit.end is None:
                span = "斜板实测"
            else:
                span = f"约 {hit.start:.3f}° 至 {hit.end:.3f}°"
            detail = f"{span}。{hit.witness:.3f}° 时穿入约 {hit.depth:.2f} mm。"
            report.issue("高", "开门干涉", door, detail, hit.other, hit.start, "°")
            report.travel.append(
                Travel(
                    *key,
                    "发现干涉",
                    hit.other.code,
                    hit.start if hit.end is not None else None,
                    hit.end,
                    hit.witness,
                    hit.depth,
                    result.uncertain,
                )
            )
        else:
            report.travel.append(
                Travel(*key, "待人工核对" if result.uncertain else "未发现干涉", uncertain=result.uncertain)
            )
    if tilted:
        report.notes.append(
            "斜置板件受边叉积方向影响，按分离轴自适应细分。仅报告实际检测出干涉的角度，区间起止留空。"
        )


def _bounds(panel: Panel, limits: Bounds, report: Report):
    violations = []
    for index, axis in enumerate("XYZ"):
        for suffix, distance in (
            ("−", limits.low[index] - panel.bounds.low[index]),
            ("+", panel.bounds.high[index] - limits.high[index]),
        ):
            if distance > report.options.tolerance + EPS:
                violations.append((axis + suffix, distance))
    if violations:
        values = "、".join(f"{axis} 方向超出 {v:.3f} mm" for axis, v in violations)
        report.issue(
            "高",
            "超出外廓",
            panel,
            values + "。请核对柜体净尺寸和板件姿态。",
            value=max(v for _, v in violations),
        )


def _connectivity(panels, edges, excluded, floor, report):
    """只沿有面积的面接触传播。已标记固定的构件可以独立成为支承源。"""
    roots = {
        p.code for p in panels if p.anchor or abs(p.bounds.low[2] - floor) <= report.options.joint_gap + EPS
    }
    stack = list(roots)
    while stack:
        key = stack.pop()
        for code in edges[key]:
            if code not in roots:
                stack.append(code)
                roots.add(code)
    by_code = {p.code: p for p in panels}
    unreachable = set(by_code) - roots - excluded
    while unreachable:
        seed = min(unreachable)
        stack, connected = [seed], set()
        while stack:
            code = stack.pop()
            if code in unreachable:
                unreachable.remove(code)
                connected.add(code)
                stack.extend(edges[code])
        if len(connected) == 1:
            report.issue(
                "中",
                "疑似悬空",
                by_code[seed],
                "未找到连接至底面或固定件的接触路径，请确认挂件、支架或间隙。",
            )
        else:
            report.findings.append(
                Finding(
                    "中",
                    "悬空组件",
                    by_code[seed].group,
                    tuple(sorted(connected)),
                    f"这 {len(connected)} 块板相互接触，但未连接到底面或固定板。请确认吊装位置。",
                )
            )


def _span(axis, half, shelf: Panel, joints):
    """将侧面接触与底面托承投影到板的一个轴上，得到支承区间与净跨。"""
    intervals = []
    for joint, peer in joints:
        if peer.kind in {"door", "back"}:
            continue
        normal = joint.normal_from(shelf.code)
        if normal[2] > -0.999 and abs(dot(axis, normal)) < 0.999:
            continue
        values = [dot(sub(v, shelf.center), axis) for v in joint.patch.points]
        left = max(-half, min(half, min(values)))
        right = max(-half, min(half, max(values)))
        intervals.append((left, right))
    if not intervals:
        return 0, 2 * half, 2 * half
    merged = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1] + EPS:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    spans = [right[0] - left[1] for left, right in zip(merged, merged[1:])]
    overhang = max(0.0, merged[0][0] + half, half - merged[-1][1])
    return len(merged), max([0.0, *spans]), overhang


def _shelf(shelf: Panel, joints, report):
    if not shelf.horizontal:
        report.issue("中", "层板方向异常", shelf, "最薄方向未与竖直轴对齐。若为斜放鞋架，请人工确认支承。")
        return
    horizontal = [(v, w) for v, w in zip(shelf.axes, shelf.half) if abs(v[2]) < 0.045]
    if not horizontal:
        return
    # 同时检查两个水平投影，优先选择存在两端支承的那一个方向。
    candidates = []
    for axis, half in horizontal:
        count, span, overhang = _span(axis, half, shelf, joints)
        candidates.append((count, span, overhang, half))
    count, span, overhang, half = max(candidates, key=lambda x: (x[0] >= 2, x[0], x[3]))
    if not shelf.anchor and (not count or overhang > max(5, 0.1 * half)):
        report.issue(
            "中",
            "层板支承待核",
            shelf,
            f"识别到 {count} 段几何支承，最大未托住端部 {overhang:.1f} mm。请确认层板托或悬臂设计。",
            value=overhang,
        )
    limit = report.options.max_span
    if limit and span > limit + EPS:
        report.issue(
            "中",
            "层板跨度偏大",
            shelf,
            f"几何净跨 {span:.1f} mm，超过设定参考值 {limit:g} mm。请结合材料、厚度、五金和荷载复核。",
            value=span,
        )
