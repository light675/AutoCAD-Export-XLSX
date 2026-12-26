# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""扫描件的极性、倾角、长表格线与分块处理。所有坐标均以左上角为原点。"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image


@dataclass(frozen=True, slots=True)
class Region:
    left: int
    top: int
    right: int
    bottom: int
    score: float
    clipped: bool = False

    @property
    def box(self):
        return self.left, self.top, self.right, self.bottom

    @property
    def height(self):
        return self.bottom - self.top

    @property
    def width(self):
        return self.right - self.left

    @property
    def area(self):
        return self.width * self.height

    def pixels(self, img):
        return img[self.top : self.bottom, self.left : self.right]

    def rotate(self, cw: int, width: int, height: int) -> Region:
        x1, y1, x2, y2 = self.box
        for _ in range((cw % 360) // 90):
            x1, y1, x2, y2 = height - y2, x1, height - y1, x2
            width, height = height, width
        return Region(x1, y1, x2, y2, self.score, self.clipped)


def rotate(img: np.ndarray, cw: int) -> np.ndarray:
    if not cw:
        return img
    return np.ascontiguousarray(np.rot90(img, -(cw // 90)))


def tilt(gray: np.ndarray) -> float:
    """优先利用长直线的主方向。证据不一致时保留原始角度。"""
    factor = min(1, 1600 / max(gray.shape))
    if factor < 1:
        gray = cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
    length = max(55, int(max(gray.shape) * 0.12))
    edges = cv2.Canny(gray, 60, 160)
    lines = cv2.HoughLinesP(edges, 1, math.pi / 720, 45, minLineLength=length, maxLineGap=12)
    if lines is None:
        return 0.0
    segments = []
    for x1, y1, x2, y2 in lines.reshape(-1, 4):
        angle = (math.degrees(math.atan2(y2 - y1, x2 - x1)) + 45) % 90 - 45
        if abs(angle) <= 10:
            segments.append((angle, math.hypot(x2 - x1, y2 - y1)))
    if len(segments) < 3:
        return 0.0
    angles, lengths = np.array(sorted(segments)).T
    total = lengths.sum()
    middle = angles[np.searchsorted(np.cumsum(lengths), total * 0.5)]
    keep = np.abs(angles - middle) < 0.65
    if sum(keep) < 3 or lengths[keep].sum() < total * 0.58:
        return 0.0
    value = float(np.average(angles[keep], weights=lengths[keep]))
    return round(value, 2) if abs(value) > 0.18 else 0.0


def normalize(page: Image.Image, cw: int, *, straighten=True) -> tuple[np.ndarray, float]:
    if min(page.size) < 14:
        raise ValueError("扫描图太窄，无法定位文字。")
    img = rotate(cv2.cvtColor(np.asarray(page), cv2.COLOR_RGB2BGR), cw)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    sample = gray[::4, ::4]
    if np.median(sample) < 100:
        img, gray = cv2.bitwise_not(img), cv2.bitwise_not(gray)
    lo, hi = np.percentile(gray[::4, ::4], (0.5, 99.5))
    if 15 < hi - lo < 130:
        img = cv2.cvtColor(np.interp(gray, [lo, hi], [0, 255]).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    angle = tilt(gray) if straighten else 0.0
    if angle:
        h, w = img.shape[:2]
        # 旋转后扩大画布，避免切掉图签、边缘标注。
        matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
        c, s = abs(matrix[0, 0]), abs(matrix[0, 1])
        width, height = math.ceil(w * c + h * s), math.ceil(h * c + w * s)
        matrix[:, 2] += [(width - w) / 2, (height - h) / 2]
        img = cv2.warpAffine(img, matrix, (width, height), borderValue=(255, 255, 255))
    return img, angle


def clear_rules(img: np.ndarray) -> np.ndarray:
    """只在识别副本抹去足够长且连续的线段，预览保留表格和尺寸线。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    w, h = gray.shape[1], gray.shape[0]
    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    mask = np.zeros_like(ink)
    for kernel in ((max(86, w // 14), 1), (1, max(90, h // 11))):
        rule = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, kernel))
        mask |= rule
    count = cv2.countNonZero(mask)
    if not count or count > 0.15 * h * w:
        return img
    result = img.copy()
    result[cv2.dilate(mask, np.ones((3, 3), np.uint8)) > 0] = 255
    return result


def _offsets(length: int, size: int) -> list[int]:
    if length <= size:
        return [0]
    n = math.ceil((length - size) / (size - 240))
    return [round(i * (length - size) / n) for i in range(n + 1)]


def tiles(img: np.ndarray, tiled: bool, size: int = 1800) -> Iterator[tuple[int, int, np.ndarray]]:
    h, w = img.shape[:2]
    if not tiled or max(h, w) <= size * 1.2:
        yield 0, 0, img
        return
    tw = w if w <= size * 1.2 else size
    th = h if h <= size * 1.2 else size
    for y in _offsets(h, th):
        for x in _offsets(w, tw):
            yield x, y, img[y : y + th, x : x + tw]


def join_edges(boxes: list[Region]) -> list[Region]:
    """合并在接缝两边都被截断的同一文字行，再从整页裁图识别一次。"""
    safe = [box for box in boxes if not box.clipped]
    clipped = sorted((b for b in boxes if b.clipped), key=lambda b: (b.top, b.left))
    pending = []
    for box in clipped:
        combined = False
        for i in range(len(pending) - 1, -1, -1):
            other = pending[i]
            if box.top - other.bottom > 1000:
                break
            dx = min(box.right, other.right) - max(box.left, other.left)
            dy = min(box.bottom, other.bottom) - max(box.top, other.top)
            if dx <= 0 or dy <= 0:
                continue
            horizontal = dy > 0.74 * max(box.height, other.height) and dx > 0.25 * min(box.width, other.width)
            vertical = dx > 0.74 * max(box.width, other.width) and dy > 0.25 * min(box.height, other.height)
            if horizontal or vertical:
                pending[i] = Region(
                    min(box.left, other.left),
                    min(box.top, other.top),
                    max(box.right, other.right),
                    max(box.bottom, other.bottom),
                    max(box.score, other.score),
                    True,
                )
                combined = True
                break
        if not combined:
            pending.append(box)
    return [*safe, *pending]


def suppress(candidates: list[Region]) -> list[Region]:
    """保留未被切片截断的框。空间索引避免在密集图纸上全量两两比较。"""
    by_cell: dict[tuple[int, int], list[Region]] = {}
    selected = []
    # 极接近的分数分档处理，优先保留较完整的长标注，防止截短的后半段占据整行。
    for box in sorted(candidates, key=lambda b: (b.clipped, -int(b.score * 10), -b.area, -b.score)):
        buckets = [
            (ix, iy)
            for ix in range(box.left // 96, box.right // 96 + 1)
            for iy in range(box.top // 96, box.bottom // 96 + 1)
        ]
        if any(_duplicate(box, other) for key in buckets for other in by_cell.get(key, ())):
            continue
        selected.append(box)
        for key in buckets:
            by_cell.setdefault(key, []).append(box)
    return sorted(selected, key=lambda b: (b.top, b.left))


def _duplicate(a: Region, b: Region) -> bool:
    width = min(a.right, b.right) - max(a.left, b.left)
    height = min(a.bottom, b.bottom) - max(a.top, b.top)
    if width <= 0 or height <= 0:
        return False
    overlap = width * height
    return overlap > 0.78 * min(a.area, b.area) or overlap > 0.36 * (a.area + b.area)


def horizontal_dividers(gray: np.ndarray) -> list[tuple[int, int, int]] | None:
    """扫描行间的长实线，供跨行关联避开相邻图框和单元格，坐标基于已摆正原图。"""
    if gray.ndim != 2:
        raise ValueError("分隔线检测需要灰度图。")
    h, w = gray.shape
    if np.median(gray[::8, ::8]) < 100:
        gray = cv2.bitwise_not(gray)
    mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    # 浅灰打印线在 Otsu 全局阈值之外。以局部竖向明暗差找回细线，保留深色实线。
    if w >= 300:
        faint = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 11)))
        cv2.threshold(faint, 18, 255, cv2.THRESH_BINARY, dst=faint)
        cv2.bitwise_or(mask, faint, dst=mask)
        del faint
    length = max(45, min(160, w // 28))
    ink = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (length, 1)))
    contours, _ = cv2.findContours(ink, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours) > 1800:
        return None
    lines = []
    for contour in contours:
        x, y, width, height = cv2.boundingRect(contour)
        if height <= max(12, h // 100):
            lines.append((x, y + height // 2, x + width))
    return lines
