# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""毫米制矩形运算。墙面为局部 X/Z 坐标，贴边不算重叠。"""

from __future__ import annotations

from dataclasses import dataclass

EPS = 1e-7


@dataclass(frozen=True)
class Rect:
    x: float
    z: float
    w: float
    h: float

    def __post_init__(self):
        if self.w <= EPS or self.h <= EPS:
            raise ValueError("矩形的宽和高必须大于零。")

    @property
    def right(self):
        return self.x + self.w

    @property
    def top(self):
        return self.z + self.h

    @property
    def center(self):
        return (self.x + self.w / 2, self.z + self.h / 2)

    @property
    def corners(self):
        return ((self.x, self.z), (self.right, self.z), (self.right, self.top), (self.x, self.top))

    def move(self, dx, dz):
        return Rect(self.x + dx, self.z + dz, self.w, self.h)

    def contains(self, other):
        return (
            self.x <= other.x + EPS
            and self.z <= other.z + EPS
            and self.right >= other.right - EPS
            and self.top >= other.top - EPS
        )

    def common(self, other):
        x, z = max(self.x, other.x), max(self.z, other.z)
        w, h = min(self.right, other.right) - x, min(self.top, other.top) - z
        if w > EPS and h > EPS:
            return Rect(x, z, w, h)
        return None

    def subtract(self, other):
        """先保留上下两块通长料，再分出左右料。各矩形不重叠。"""
        cut = self.common(other)
        if not cut:
            return [self]
        out = []
        if cut.z > self.z + EPS:
            out.append(Rect(self.x, self.z, self.w, cut.z - self.z))
        if cut.top < self.top - EPS:
            out.append(Rect(self.x, cut.top, self.w, self.top - cut.top))
        if cut.x > self.x + EPS:
            out.append(Rect(self.x, cut.z, cut.x - self.x, cut.h))
        if cut.right < self.right - EPS:
            out.append(Rect(cut.right, cut.z, self.right - cut.right, cut.h))
        return out


def outline(row):
    margin = row.get("margin", 0)
    extra = row.get("trim", 0)
    return Rect(
        row["x"] - margin - extra,
        row.get("z", 0) - margin,
        row["width"] + 2 * (margin + extra),
        row["height"] + 2 * margin + extra,
    )


def split_panels(row, exclusions, limit):
    n = row["pieces"]
    if not n:
        raise ValueError("分格数必须至少为 1。")
    gap = row["gap"]
    # 先舍入边界而非单板宽度，避免多格累计误差。
    pitch = (row["width"] + gap) / n
    if pitch - gap < 0.001:
        raise ValueError("分缝占满了可用宽度。")
    panels = []
    for i in range(n):
        left = round(row["x"] + i * pitch, 3)
        right = round(row["x"] + (i + 1) * pitch - gap, 3)
        pieces = [Rect(left, row["z"], right - left, row["height"])]
        for name, other in exclusions:
            if row["cutouts"] == "报冲突" and any(p.common(other) for p in pieces):
                raise ValueError(f"与 {name} 重叠，请调整位置或选择拆板。")
            pieces = [q for p in pieces for q in p.subtract(other)]
            if len(pieces) + len(panels) > limit:
                raise ValueError("拆板数量过多，请分墙生成。")
        panels.extend(pieces)
    if not panels:
        raise ValueError("护墙板区域被其他构件完全遮挡。")
    return panels
