# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""有向长方体相交和接触区域。外包框只用于快速筛选，不直接判定干涉。"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from itertools import product

from .math3d import EPS, WORLD, Vector, add, cross, dot, mul, sub, unit
from .model import Panel


@dataclass(frozen=True)
class Separation:
    """最大投影间隔，正值为分离，负值的绝对值为最小平移穿入深度。"""

    distance: float
    normal: Vector  # 从 A 指向 B


def candidates(panels: list[Panel], margin: float):
    """按相对最分散的轴扫掠，避免处理明显相离的板件。"""
    if len(panels) < 2:
        return

    def distribution(axis):
        lo = min(p.bounds.low[axis] for p in panels)
        hi = max(p.bounds.high[axis] for p in panels)
        return (hi - lo) / max(EPS, sum(p.bounds.size[axis] for p in panels))

    axis = max(range(3), key=distribution)
    others = [i for i in range(3) if i != axis]
    active = []
    for current in sorted(panels, key=lambda p: p.bounds.low[axis]):
        lo, hi = current.bounds.low, current.bounds.high
        active = [p for p in active if p.bounds.high[axis] + margin + EPS >= lo[axis]]
        for peer in active:
            if all(
                peer.bounds.high[k] + margin + EPS >= lo[k] and hi[k] + margin + EPS >= peer.bounds.low[k]
                for k in others
            ):
                yield peer, current
        active.append(current)


def separating_axes(a: Panel, b: Panel):
    if a.axes == b.axes:
        yield from a.axes
        return
    yield from a.axes
    yield from b.axes
    for x, y in product(a.axes, b.axes):
        v = cross(x, y)
        if dot(v, v) > EPS**2:
            yield unit(v)


def separation(a: Panel, b: Panel) -> Separation:
    """分离轴定理。比较六个面法向和九个边叉积，平行或共线轴不影响结论。"""
    delta = sub(b.center, a.center)
    best, normal = -math.inf, WORLD[0]
    for axis in separating_axes(a, b):
        offset = dot(delta, axis)
        gap = abs(offset) - a.radius(axis) - b.radius(axis)
        if gap > best + EPS:
            best, normal = gap, (axis if offset >= 0 else mul(axis, -1))
    return Separation(0.0 if abs(best) < EPS else best, normal)


def coincident(a: Panel, b: Panel, tolerance=0.001) -> bool:
    if math.dist(a.center, b.center) > tolerance:
        return False
    return all(any(math.dist(x, y) <= tolerance for y in b.corners) for x in a.corners)


@dataclass(frozen=True)
class Patch:
    """投影到两平行接触面中间的交叠多边形。"""

    area: float
    points: tuple[Vector, ...]


def _tangent(panel, normal):
    axis = max(range(3), key=lambda k: abs(dot(panel.axes[k], normal)))
    if abs(dot(panel.axes[axis], normal)) < 1 - 1e-7:
        return None
    return [(p, s) for k, (p, s) in enumerate(zip(panel.axes, panel.half)) if k != axis]


def _clip(points: list[tuple[float, float]], axis: int, sign: int, extent: float):
    result = []
    previous = points[-1]
    d1 = sign * previous[axis] - extent
    for current in points:
        d2 = sign * current[axis] - extent
        if (d1 > 0) != (d2 > 0):
            t = d1 / (d1 - d2)
            result.append(tuple((1 - t) * a + t * b for a, b in zip(previous, current)))
        if d2 <= 0:
            result.append(current)
        previous, d1 = current, d2
    return result


def contact_patch(a: Panel, b: Panel, gap: Separation) -> Patch | None:
    """裁剪两块板的相对平面。仅点接触或棱接触不构成支承。"""
    normal = gap.normal
    fa = _tangent(a, normal)
    fb = _tangent(b, normal)
    if fa is None or fb is None:
        return None
    (u, du), (v, dv) = fa
    (s, ds), (t, dt) = fb
    center = sub(b.center, a.center)
    points = []
    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        pt = add(center, add(mul(s, sx * ds), mul(t, sy * dt)))
        points.append((dot(pt, u), dot(pt, v)))
    for axis, half in enumerate((du, dv)):
        for sign in (-1, 1):
            points = _clip(points, axis, sign, half)
            if len(points) < 3:
                return None
    area = abs(sum(x * y2 - y * x2 for (x, y), (x2, y2) in zip(points, points[1:] + points[:1]))) / 2
    if area < EPS:
        return None
    origin = add(a.center, mul(normal, a.radius(normal) + gap.distance / 2))
    return Patch(area, tuple(add(origin, add(mul(u, x), mul(v, y))) for x, y in points))


def opened(panel: Panel, degrees: float) -> Panel:
    """从柜前观察。铰链轴位于门板正面的左边缘或右边缘，绕世界 Z 轴向外打开。"""
    if panel.hinge not in ("left", "right") or abs(panel.axes[2][2] - 1) > 1e-6:
        raise ValueError("门扇需在局部 X 方向有宽度、Y 方向有厚度、Z 竖直，并注明左右铰链。")
    side = -1 if panel.hinge == "left" else 1
    pivot = add(
        panel.center, add(mul(panel.axes[0], side * panel.half[0]), mul(panel.axes[1], -panel.half[1]))
    )
    x, y, z = sub(panel.center, pivot)
    angle = math.radians(side * degrees)
    c, s = math.cos(angle), math.sin(angle)
    return replace(
        panel,
        center=add(pivot, (c * x - s * y, s * x + c * y, z)),
        rotation=(0, 0, panel.rotation[2] + side * degrees),
    )


def first_swing_clash(door: Panel, neighbors: list[Panel], tolerance: float, max_angle=90, step=5):
    """按离散角度检查柜门与静止板件。返回首个检测到的角度，无法证明整个行程无碰撞。"""
    targets = [p for p in neighbors if p.code != door.code]
    for degrees in range(step, max_angle + 1, step):
        moved = opened(door, degrees)
        for other in targets:
            if any(
                moved.bounds.low[k] >= other.bounds.high[k] - tolerance
                or other.bounds.low[k] >= moved.bounds.high[k] - tolerance
                for k in range(3)
            ):
                continue
            gap = separation(moved, other)
            if gap.distance < -tolerance - EPS:
                return degrees, other, -gap.distance
    return None
