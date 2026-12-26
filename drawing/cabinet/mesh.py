# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""将封闭、六面平直的实体恢复为有向板件。拒绝仅凭轴对齐外包框近似复杂实体。"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from itertools import permutations, product

from .math3d import ZERO, add, cross, dot, euler, mul, sub, unit, vector, world
from .model import Panel

# 先保留亚微米级小数。过早取整会让倾斜薄板的窄面法向偏转，放大到另一端就会偏离角点。
PRECISION = 9
ANGLE_TOL = 1e-7


def _edge(a, b):
    return (a, b) if a < b else (b, a)


def _face(raw):
    points = []
    for point in raw:
        xyz = tuple(round(q, PRECISION) for q in vector(point, "网格顶点"))
        if not points or xyz != points[-1]:
            points.append(xyz)
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    if len(points) < 3 or len(set(points)) != len(points):
        raise ValueError("网格存在退化面。")
    return tuple(points)


def _edges(face):
    return (_edge(a, b) for a, b in zip(face, face[1:] + face[:1]))


def components(faces):
    """按共享边连通，不能仅因角点重合而把两块板合并。"""
    parts = []
    shared = defaultdict(list)
    for raw in faces:
        face = _face(raw)
        for edge in _edges(face):
            shared[edge].append(len(parts))
        parts.append(face)
        if len(parts) > 100000:
            raise ValueError("单组曲面数超过 100000。")
    seen = set()
    for seed in range(len(parts)):
        if seed in seen:
            continue
        group = []
        stack = [seed]
        while stack:
            n = stack.pop()
            if n in seen:
                continue
            seen.add(n)
            face = parts[n]
            group.append(face)
            for edge in _edges(face):
                if len(shared[edge]) > 2:
                    raise ValueError("同一条边连接三个以上面，无法可靠拆分。")
                stack.extend(shared[edge])
        yield group


def _normal_area(face):
    start = face[0]
    area = ZERO
    for x, y in zip(face[1:], face[2:]):
        area = add(area, cross(sub(x, start), sub(y, start)))
    if math.hypot(*area) < 1e-8:
        raise ValueError("网格有零面积面。")
    return unit(area), math.hypot(*area) / 2


def _principal_axes(normals):
    distinct = []
    for vector_ in normals:
        if any(abs(dot(vector_, existing)) > 1 - ANGLE_TOL for existing in distinct):
            continue
        if any(abs(dot(vector_, existing)) > ANGLE_TOL for existing in distinct):
            raise ValueError("表面未互相垂直，可能为斜切或异形件。")
        distinct.append(vector_)
    if len(distinct) != 3:
        raise ValueError("网格缺少三个独立方向。")
    # 尽量令局部 X/Y/Z 对应世界 X/Y/Z，反射图块也转换为右手正交坐标系。
    closest = max(permutations(distinct), key=lambda axes: sum(abs(a[i]) for i, a in enumerate(axes)))
    u, v, _ = (mul(a, -1.0 if a[i] < 0 else 1.0) for i, a in enumerate(closest))
    w = unit(cross(u, v))
    return u, unit(cross(w, u)), w


def cuboid(faces, code, name, **attributes) -> Panel:
    """验证闭合边、正交性、六个外表面的范围与面积，还须实际具有八个角点。"""
    faces = [_face(f) for f in faces]
    ledger = Counter(edge for face in faces for edge in _edges(face))
    if len(faces) < 6 or any(v != 2 for v in ledger.values()):
        raise ValueError("网格未闭合或有重叠面。")
    properties = [_normal_area(face) for face in faces]
    axes = _principal_axes(n for n, _ in properties)
    origin = faces[0][0]
    local = {p: tuple(dot(sub(p, origin), axis) for axis in axes) for face in faces for p in face}
    limits = [(min(c), max(c)) for c in zip(*local.values())]
    sizes = tuple(hi - lo for lo, hi in limits)
    eps = max(2e-5, max(sizes) * 1e-7)
    if min(sizes) <= eps:
        raise ValueError("网格没有实体厚度。")
    if len(local) > 100000:
        raise ValueError("单个实体的顶点数量过多。")
    for vertex in product(*limits):
        if not any(math.dist(vertex, q) < eps for q in local.values()):
            raise ValueError("缺少外廓角点，可能为倒角件。")
    areas = Counter()
    for face, (normal, area) in zip(faces, properties):
        index = max(range(3), key=lambda i: abs(dot(normal, axes[i])))
        for side, plane in enumerate(limits[index]):
            if all(abs(local[p][index] - plane) <= eps for p in face):
                areas[index, side] += area
                break
        else:
            raise ValueError("含内凹面或孔槽，无法按矩形板核查。")
    for index, side in product(range(3), range(2)):
        expected = math.prod(sizes) / sizes[index]
        if not math.isclose(areas[index, side], expected, rel_tol=1e-5, abs_tol=1e-5):
            raise ValueError("外表面覆盖不完整或存在重复面。")
    center = add(origin, world(axes, tuple((lo + hi) / 2 for lo, hi in limits)))
    return Panel(code, name, center, sizes, rotation=euler(axes), **attributes)
