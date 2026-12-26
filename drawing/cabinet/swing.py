# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""单扇平开门扫掠。竖直长方体间求解连续角度区间，斜置障碍物额外用三维分离轴复核。

门在正面边缘绕 Z 轴转动，其他板件静止。每个投影方向必须同时满足两个严格不等式：
运动物体的最大投影超过静止物体的最小投影加公差，反向也成立。每个顶点的投影形如
a cos(t) + b sin(t) + c，可直接解出满足条件的角度集合。全程用弧度，输出换算为度。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .geometry import hinge_axis, opened, separation
from .math3d import EPS, dot, mul, sub
from .model import Panel

Interval = tuple[float, float]
TURN = 2 * math.pi
MIN_INTERVAL = 1e-12
OBLIQUE_RESOLUTION = math.radians(0.001)
MAX_REFINEMENTS = 160


@dataclass(frozen=True)
class Hit:
    other: Panel
    start: float  # 竖直板为区间起点。斜板为实测相交的角度。
    witness: float
    depth: float
    end: float | None


@dataclass
class Sweep:
    hit: Hit | None = None
    oblique: int = 0
    uncertain: int = 0
    tested: int = 0


def _union(intervals: list[Interval]) -> list[Interval]:
    merged = []
    for a, b in sorted(intervals):
        if b - a <= MIN_INTERVAL:
            continue
        if merged and a < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def _common(first, second):
    return _union([(max(a, c), min(b, d)) for a, b in first for c, d in second if a < d and c < b])


def _above(a, b, threshold, stop):
    """0 ≤ t ≤ stop ≤ π 内解 a cos(t)+b sin(t)>threshold。"""
    radius = math.hypot(a, b)
    if threshold >= radius:
        return []
    if threshold < -radius:
        return [(0.0, stop)]
    phase = math.atan2(b, a)
    arc = math.acos(max(-1.0, min(1.0, threshold / radius)))
    return [
        (max(0.0, p - arc), min(stop, p + arc))
        for p in (phase, phase + TURN)
        if p - arc < stop and p + arc > 0
    ]


def _support(corners, sign, axis, threshold, stop):
    u, v, w = axis
    choices = []
    for x, y, z in corners:
        intervals = _above(x * u + y * v, sign * (x * v - y * u), threshold - z * w, stop)
        if intervals == [(0.0, stop)]:
            return intervals
        choices.extend(intervals)
    return _union(choices)


def _constrain(windows, axis, corners, sign, fixed, center, tol, stop):
    """若一个面法向为分离轴，剔除对应角度。这里中心和角点都相对铰轴原点。"""
    offset = dot(center, axis)
    half = fixed.radius(axis)
    windows = _common(windows, _support(corners, sign, axis, offset - half + tol, stop))
    if windows:
        windows = _common(windows, _support(corners, sign, mul(axis, -1), -offset - half + tol, stop))
    return windows


def _upright(panel):
    # 轴可重排，水平层板的厚度未必是第三个局部尺寸。
    return any(math.hypot(v[0], v[1]) < 1e-11 for v in panel.axes)


def _vertices(panel, pivot, flat):
    values = tuple(sub(p, pivot) for p in panel.corners)
    return values[::2] if flat and math.hypot(*panel.axes[2][:2]) < 1e-11 else values


def _windows(door, other, pivot, sign, tol, stop, flat):
    """对静止面直接转动门，对活动面反转障碍物。竖直板间的边叉积不会产生新的轴。"""
    windows = [(0.0, stop)]
    for fixed, moving, direction in ((other, door, sign), (door, other, -sign)):
        points = _vertices(moving, pivot, flat)
        center = sub(fixed.center, pivot)
        for axis in fixed.axes:
            if math.hypot(axis[0], axis[1]) < 1e-11:
                continue  # 高度重叠已单独检查
            windows = _constrain(windows, axis, points, direction, fixed, center, tol, stop)
            if not windows:
                return []
    return windows


def _witness(door, other, angle, tol):
    degrees = math.degrees(angle)
    depth = -separation(opened(door, degrees), other).distance
    return (degrees, depth) if depth > tol else None


def _flat_hit(door, other, windows, tol, step):
    """显示角度优先在区间内部选择。即使区间比步长窄，也会检查其中点。"""
    for lo, hi in windows:
        first = (math.floor(lo / step) + 1) * step if step else None
        mid = (lo + hi) / 2
        for angle in (first, mid) if first and first < hi - MIN_INTERVAL else (mid,):
            if found := _witness(door, other, angle, tol):
                return Hit(other, math.degrees(lo), *found, math.degrees(hi))
    return None


def _tilted_hit(door, other, pivot, sign, windows, tol, stop):
    """斜板需要边叉积方向。按当前分离轴连续剔除角区间，余下区间自适应细分。

    只报告通过 15 轴检测的姿态。剩余区间过小或预算耗尽时显式标明未决。
    """
    corners = _vertices(door, pivot, False)
    center = sub(other.center, pivot)
    queue = list(reversed(windows))
    hit = None
    uncertain = False
    for _ in range(MAX_REFINEMENTS):
        if not queue:
            break
        lo, hi = queue.pop()
        mid = (lo + hi) / 2
        degrees = math.degrees(mid)
        result = separation(opened(door, degrees), other)
        if result.distance < -tol:
            hit = Hit(other, degrees, degrees, -result.distance, None)
            queue.clear()
            if mid - lo > OBLIQUE_RESOLUTION:
                queue.append((lo, mid))
            continue
        remaining = _constrain([(lo, hi)], result.normal, corners, sign, other, center, tol, stop)
        for start, end in reversed(remaining):
            if end - start < OBLIQUE_RESOLUTION:
                uncertain = True
                continue
            cut = (start + end) / 2
            queue.extend(((cut, end), (start, cut)))
    return hit, bool(queue) or uncertain


def sweep(door: Panel, neighbors: list[Panel], tolerance: float, max_angle=90, *, step=None) -> Sweep:
    """独立打开一扇门，返回首个可复现干涉及未充分核实的倾斜障碍物计数。"""
    if (
        not 0 < max_angle <= 180
        or not 0 <= tolerance < math.inf
        or (step is not None and not 0 < step <= 180)
    ):
        raise ValueError("开门角度应大于 0 且不超过 180°，穿入公差须为非负有限值。")
    pivot, sign = hinge_axis(door)
    bounds = door.bounds
    radius = math.hypot(*door.size[:2])
    stop = math.radians(max_angle)
    step = math.radians(step) if step is not None else None
    tol = tolerance + EPS
    report = Sweep()
    for other in neighbors:
        if other.group == door.group and other.code == door.code:
            continue
        b = other.bounds
        if b.high[2] <= bounds.low[2] + tol or b.low[2] >= bounds.high[2] - tol:
            continue
        if any(b.high[i] < pivot[i] - radius or b.low[i] > pivot[i] + radius for i in (0, 1)):
            continue
        # 从 0 到 180°，门在柜深轴的最远投影不大于闭合时的后表面。
        rear = door.axes[1]
        if dot(sub(other.center, pivot), rear) - other.radius(rear) >= door.size[1] - tol:
            continue
        report.tested += 1
        flat = _upright(other)
        windows = _windows(door, other, pivot, sign, tol, stop, flat)
        if not windows:
            continue
        if flat:
            hit = _flat_hit(door, other, windows, tol, step)
            if not hit:
                report.uncertain += 1
        else:
            report.oblique += 1
            hit, uncertain = _tilted_hit(door, other, pivot, sign, windows, tol, stop)
            report.uncertain += int(uncertain)
        if hit and (
            report.hit is None or (hit.start, other.code) < (report.hit.start, report.hit.other.code)
        ):
            report.hit = hit
    return report
