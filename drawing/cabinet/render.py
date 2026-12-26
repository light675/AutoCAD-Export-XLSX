# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""共享正交三维预览。按像素比较面深度，与视图相同的编号缓冲也用于点选。"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
from PIL import Image, ImageDraw

from .geometry import opened
from .math3d import Vector, add, cross, dot, extrema, mul, sub
from .model import FACES, Panel

PALETTE = {
    "side": (186, 210, 198),
    "shelf": (240, 205, 158),
    "top": (201, 219, 203),
    "bottom": (187, 209, 195),
    "back": (198, 216, 219),
    "door": (130, 184, 177),
    "divider": (209, 222, 203),
    "plinth": (151, 177, 166),
    "other": (182, 203, 211),
}
MARKS = {"高": (239, 104, 86), "中": (247, 174, 70), "选中": (23, 183, 151), "提示": (131, 172, 214)}


@dataclass(frozen=True)
class Camera:
    azimuth: float = 32.0
    elevation: float = 19.0
    zoom: float = 1.0
    offset: tuple[float, float] = (0, 0)

    @property
    def axes(self):
        az, el = math.radians(self.azimuth), math.radians(self.elevation)
        right = (math.cos(az), math.sin(az), 0.0)
        view = (math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el))
        return right, cross(view, right), view


@dataclass
class View:
    image: Image.Image
    ids: np.ndarray
    panels: list[Panel]

    def pick(self, x: int, y: int) -> Panel | None:
        if 0 <= y < self.ids.shape[0] and 0 <= x < self.ids.shape[1]:
            i = int(self.ids[y, x])
            if i >= 0:
                return self.panels[i]
        return None


def _paint_face(rgb, z, ids, points, color, serial):
    """反解投影平行四边形的两个参数，从三维顶点插值得到每个像素的精确深度。"""
    a, b, _, d = points
    bx, by, bz = sub(b, a)
    dx, dy, dz = sub(d, a)
    det = bx * dy - by * dx
    if abs(det) < 1e-5:
        return
    lo, hi = extrema(points)
    left, top = max(0, math.floor(lo[0])), max(0, math.floor(lo[1]))
    right, bottom = min(z.shape[1], math.ceil(hi[0]) + 1), min(z.shape[0], math.ceil(hi[1]) + 1)
    if left >= right or top >= bottom:
        return
    # 分条渲染，近距离放大单块板件也能控制峰值内存。
    for first in range(top, bottom, 256):
        last = min(first + 256, bottom)
        ys = np.arange(first, last, dtype=np.float32)[:, None] + 0.5 - a[1]
        xs = np.arange(left, right, dtype=np.float32)[None, :] + 0.5 - a[0]
        u = (xs * dy - ys * dx) / det
        v = (ys * bx - xs * by) / det
        depth = a[2] + u * bz + v * dz
        area = np.s_[first:last, left:right]
        visible = (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1) & (depth > z[area])
        if not visible.any():
            continue
        z[area][visible] = depth[visible]
        ids[area][visible] = serial
        rgb[area][visible] = color
        # 轮廓线随屏幕像素缩放，不随局部边长变粗。
        s = min(0.21, 0.86 * math.hypot(dx, dy) / abs(det))
        t = min(0.21, 0.86 * math.hypot(bx, by) / abs(det))
        edge = visible & ((u < s) | (u > 1 - s) | (v < t) | (v > 1 - t))
        rgb[area][edge] = (color.astype(np.float32) * 0.70).astype(np.uint8)


def _background(width, height, base, fit, project, grid):
    canvas = Image.new("RGB", (width, height), "#F6F9F8")
    if grid:
        draw = ImageDraw.Draw(canvas)
        cx, cy, cz = base
        dx = max(1, fit / 10)
        for k in range(-11, 12):
            tint = "#DFE9E6" if k % 5 == 0 else "#E9F0EE"
            for a, b in (
                [(cx + k * dx, cy - 11 * dx, cz), (cx + k * dx, cy + 11 * dx, cz)],
                [(cx - 11 * dx, cy + k * dx, cz), (cx + 11 * dx, cy + k * dx, cz)],
            ):
                draw.line([project(a)[:2], project(b)[:2]], fill=tint, width=1)
    return np.array(canvas)


def render(
    panels: list[Panel],
    width: int = 720,
    height: int = 780,
    *,
    camera: Camera = Camera(),
    marks: dict[str, str] | None = None,
    show_doors=True,
    show_back=True,
    spread: float = 0,
    swing: float = 0,
    moving_door: str | None = None,
    grid: bool = True,
    fit_panels: list[Panel] | None = None,
) -> View:
    if not panels or not (0 < width <= 4000 and 0 < height <= 4000):
        raise ValueError("三维预览需要板件和有效的画面尺寸。")
    marks = marks or {}
    # 双图对比时固定同一世界坐标范围，避免分别居中后看不见整柜错位或漏件。
    lo, hi = extrema(v for p in (fit_panels or panels) for v in (p.bounds.low, p.bounds.high))
    center = mul(add(lo, hi), 0.5)
    span = max(sub(hi, lo))
    right, up, view = camera.axes
    visible = []
    for i, panel in enumerate(panels):
        if panel.kind == "door" and not show_doors or panel.kind == "back" and not show_back:
            continue
        if panel.kind == "door" and panel.hinge and swing and moving_door in (None, panel.code):
            try:
                panel = opened(panel, swing)
            except ValueError:
                pass
        if spread:
            panel = replace(panel, center=add(panel.center, mul(sub(panel.center, center), spread)))
        visible.append((i, panel))
    fallback = list(enumerate(fit_panels)) if fit_panels else visible or list(enumerate(panels))
    x_values = []
    y_values = []
    for _, panel in fallback:
        for point in panel.corners:
            v = sub(point, center)
            x_values.append(dot(v, right))
            y_values.append(dot(v, up))
    screen_w, screen_h = max(x_values) - min(x_values), max(y_values) - min(y_values)
    x0, y0 = (max(x_values) + min(x_values)) / 2, (max(y_values) + min(y_values)) / 2
    scale = 0.87 * camera.zoom * min(width / max(screen_w, 1e-6), height / max(screen_h, 1e-6))

    def project(point: Vector) -> Vector:
        v = sub(point, center)
        return (
            (dot(v, right) - x0) * scale + width * (0.5 + camera.offset[0]),
            (y0 - dot(v, up)) * scale + height * (0.5 + camera.offset[1]),
            dot(v, view),
        )

    rgb = _background(width, height, (center[0], center[1], lo[2]), span, project, grid)
    depth = np.full((height, width), -np.inf, dtype=np.float32)
    ids = np.full((height, width), -1, dtype=np.int32)
    light = (-0.39, -0.47, 0.79)
    for index, panel in visible:
        points = [project(v) for v in panel.corners]
        base = MARKS.get(marks.get(panel.code), PALETTE[panel.kind])
        for i, face in enumerate(FACES):
            normal = mul(panel.axes[i // 2], 1 if i % 2 else -1)
            if dot(normal, view) <= 1e-7:
                continue
            brightness = min(1.12, max(0.62, 0.79 + 0.22 * dot(normal, light) + 0.11 * dot(normal, view)))
            tone = np.clip(np.array(base) * brightness, 0, 255).astype(np.uint8)
            _paint_face(rgb, depth, ids, [points[n] for n in face], tone, index)
    return View(Image.fromarray(rgb), ids, panels)
