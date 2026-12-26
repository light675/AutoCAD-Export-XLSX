# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""平面定位图使用毫米坐标，预先翻转 Y 轴，避免文字跟随画布镜像。"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFontMetricsF, QPainterPath, QPolygonF, QTransform

from drawing.locator.index import Mark, Sheet

FONT_SIZE = 64
ROW_STEP = 1.62 * FONT_SIZE


def outline(points):
    return QPolygonF([QPointF(x, -y) for x, y in points])


def background(paths):
    """合并小路径并分块。放大图纸时快速剔除完全不相交的块。"""
    joined = QPainterPath()
    for points in paths:
        joined.addPolygon(outline(points))
        if joined.elementCount() >= 650:
            yield joined.boundingRect().adjusted(-0.01, -0.01, 0.01, 0.01), joined
            joined = QPainterPath()
    if not joined.isEmpty():
        yield joined.boundingRect().adjusted(-0.01, -0.01, 0.01, 0.01), joined


@dataclass
class Glyph:
    mark: Mark
    polygon: QPolygonF
    bounds: QRectF
    lines: list[str]
    offset: QPointF

    @classmethod
    def make(cls, mark, metrics):
        if mark.kind == "图块":
            h = mark.height
            box = QRectF(mark.x - h, -mark.y - h, 2 * h, 2 * h)
            return cls(mark, QPolygonF(box), box, [], QPointF())
        if mark.path:
            polygon = outline(mark.path)
            return cls(mark, polygon, polygon.boundingRect(), [], QPointF())
        lines = [s[:256] for s in mark.text.splitlines()[:48]] or [""]
        width = max(FONT_SIZE * 0.6, *(metrics.horizontalAdvance(s) for s in lines))
        height = (len(lines) - 1) * ROW_STEP + FONT_SIZE * 1.25
        pos = max(0, min(8, int(mark.alignment or 1) - 1))
        rect = QRectF(-width * (pos % 3) / 2, -height * (pos // 3) / 2, width, height)
        scale = mark.height / FONT_SIZE
        t = QTransform().translate(mark.x, -mark.y).rotate(-mark.angle).scale(scale, scale)
        return cls(mark, t.map(QPolygonF(rect)), t.mapRect(rect), lines, rect.topLeft())

    def view(self):
        """文字周围留出若干行上下文，短编号不会撑满整个屏幕。"""
        if self.mark.path:
            return self.bounds
        h = self.mark.height
        pad_x = max(2 * h, 15 * h - self.bounds.width() / 2)
        pad_y = max(2 * h, 8 * h - self.bounds.height() / 2)
        return self.bounds.adjusted(-pad_x, -pad_y, pad_x, pad_y)

    def contains(self, point, tol):
        bounds = self.bounds
        if not bounds.adjusted(-tol, -tol, tol, tol).contains(point):
            return False
        if not self.mark.path and not bounds.contains(point):
            return True
        return self.polygon.containsPoint(point, Qt.OddEvenFill)


class Plan:
    def __init__(self, sheet: Sheet, font):
        self.sheet = sheet
        self.font = font
        font.setPixelSize(FONT_SIZE)
        metrics = QFontMetricsF(font)
        self.items = [Glyph.make(m, metrics) for m in sheet.marks]
        self.paths = list(background(sheet.paths))
        self.extent = QRectF()
        for item in self.items:
            self.extent = self.extent.united(item.bounds)
        for bounds, _ in self.paths:
            self.extent = self.extent.united(bounds)

    def pick(self, point, tol):
        """点在图框内部时优先选文字或小板件，双重框返回最小包围对象。"""
        rank = {"文字": 0, "图块": 1, "板件": 2, "图框": 3}
        hits = (
            (rank[it.mark.kind], it.bounds.width() * it.bounds.height(), i)
            for i, it in enumerate(self.items)
            if it.contains(point, tol)
        )
        best = min(hits, default=None)
        return best[2] if best else None
