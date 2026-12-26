# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""右手坐标系。X 为柜宽，Y 从前往后，Z 向上。内部长度单位为毫米。"""

from __future__ import annotations

import math
from collections.abc import Iterable

Vector = tuple[float, float, float]
Basis = tuple[Vector, Vector, Vector]
ZERO: Vector = (0.0, 0.0, 0.0)
WORLD: Basis = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
EPS = 1e-8


def vector(value: Iterable, name: str = "坐标", *, positive=False) -> Vector:
    try:
        if isinstance(value, (str, bytes, dict)):
            raise ValueError()
        values = tuple(value)
        if any(isinstance(v, bool) for v in values):
            raise ValueError()
        x, y, z = map(float, values)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name}必须由三个数字组成。") from exc
    if not all(math.isfinite(v) and abs(v) <= 1e10 for v in (x, y, z)):
        raise ValueError(f"{name}包含无穷值或超出有效范围。")
    if positive and min(x, y, z) <= 0:
        raise ValueError(f"{name}必须均大于 0。")
    return x, y, z


def dot(a: Vector, b: Vector) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def add(a: Vector, b: Vector) -> Vector:
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


def sub(a: Vector, b: Vector) -> Vector:
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def mul(a: Vector, scale: float) -> Vector:
    return a[0] * scale, a[1] * scale, a[2] * scale


def cross(a: Vector, b: Vector) -> Vector:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def unit(a: Vector) -> Vector:
    length = math.sqrt(dot(a, a))
    if length < EPS:
        raise ValueError("零向量没有方向。")
    return mul(a, 1 / length)


def world(axes: Basis, local: Vector) -> Vector:
    return add(add(mul(axes[0], local[0]), mul(axes[1], local[1])), mul(axes[2], local[2]))


def basis(degrees: Vector) -> Basis:
    """绕中心依次绕世界 X、Y、Z 轴旋转，返回三个局部轴在世界坐标中的单位向量。"""
    if degrees == ZERO:
        return WORLD
    x, y, z = map(math.radians, degrees)
    cx, cy, cz = math.cos(x), math.cos(y), math.cos(z)
    sx, sy, sz = math.sin(x), math.sin(y), math.sin(z)
    return (
        (cy * cz, cy * sz, -sy),
        (sx * sy * cz - cx * sz, sx * sy * sz + cx * cz, sx * cy),
        (cx * sy * cz + sx * sz, cx * sy * sz - sx * cz, cx * cy),
    )


def euler(axes: Basis) -> Vector:
    """从正交右手基反解角度。俯仰为 ±90° 时固定横滚为 0。"""
    u, v, w = axes
    cy = math.hypot(u[0], u[1])
    pitch = math.atan2(-u[2], cy)
    if cy > EPS:
        roll = math.atan2(v[2], w[2])
        yaw = math.atan2(u[1], u[0])
    else:
        roll = 0.0
        yaw = math.atan2(-v[0], v[1])
    return tuple(math.degrees(a) for a in (roll, pitch, yaw))


def extrema(points: Iterable[Vector]) -> tuple[Vector, Vector]:
    columns = tuple(zip(*points))
    if len(columns) != 3:
        raise ValueError("缺少有效的三维坐标。")
    return tuple(map(min, columns)), tuple(map(max, columns))
