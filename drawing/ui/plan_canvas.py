# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""DXF 定位画布。仅用压缩过的坐标，在内存中画简化示意。"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QTransform
from PySide6.QtWidgets import QWidget

from .plan_geometry import FONT_SIZE, ROW_STEP, Plan


def stroke(color, width):
    pen = QPen(QColor(color))
    pen.setWidthF(width)
    pen.setCosmetic(True)
    return pen


class PlanCanvas(QWidget):
    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("DXF 平面定位图")
        self.setMinimumSize(260, 210)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.OpenHandCursor)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.plan = None
        self.down = None
        self.selected = None
        self.linked = set()
        self.center = QPointF()
        self.scale = 1.0
        self.fitting = None

    def load(self, sheet, indices):
        self.plan = Plan(sheet, self.font())
        self.linked = set(indices)
        self.selected = None
        self.fit()

    def fit(self, index=None):
        if not self.plan:
            return
        rect = self.plan.items[index].view() if index is not None else self.plan.extent
        self.fitting = rect
        self._apply_fit()

    def _apply_fit(self):
        rect = self.fitting
        if rect is None:
            return
        self.center = rect.center()
        self.scale = max(
            1e-11,
            min(
                (self.width() - 54) / max(0.01, rect.width()),
                (self.height() - 54) / max(0.01, rect.height()),
                1e5,
            ),
        )
        self.update()

    def resizeEvent(self, event):
        self._apply_fit()
        super().resizeEvent(event)

    def select(self, index, zoom=True):
        self.selected = index
        if zoom:
            self.fit(index)
        self.update()

    def mapping(self):
        return QTransform(
            self.scale,
            0.0,
            0.0,
            self.scale,
            self.width() / 2 - self.center.x() * self.scale,
            self.height() / 2 - self.center.y() * self.scale,
        )

    def scene_point(self, pos):
        offset = pos - QPointF(self.width() / 2, self.height() / 2)
        return self.center + offset / self.scale

    def mousePressEvent(self, event):
        if event.button() in (Qt.LeftButton, Qt.MiddleButton):
            self.down = (event.position(), self.center)
            self.setCursor(Qt.ClosedHandCursor)
            self.setFocus()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.down is not None:
            self.fitting = None
            self.center = self.down[1] - (event.position() - self.down[0]) / self.scale
            self.update()

    def mouseReleaseEvent(self, event):
        if self.down is None:
            return
        origin, _ = self.down
        self.down = None
        self.setCursor(Qt.OpenHandCursor)
        if (
            self.plan
            and (event.position() - origin).manhattanLength() < 5
            and event.button() == Qt.LeftButton
        ):
            chosen = self.plan.pick(self.scene_point(event.position()), 3 / self.scale)
            if chosen is not None:
                self.picked.emit(chosen)

    def mouseDoubleClickEvent(self, event):
        if self.plan and event.button() == Qt.LeftButton:
            chosen = self.plan.pick(self.scene_point(event.position()), 3 / self.scale)
            if chosen is not None:
                self.picked.emit(chosen)
                self.fit(chosen)
            else:
                self.fit()

    def zoom(self, factor, pos=None):
        pos = pos if pos is not None else QPointF(self.width() / 2, self.height() / 2)
        before = self.scene_point(pos)
        self.fitting = None
        self.scale = min(1e5, max(1e-11, self.scale * factor))
        self.center += before - self.scene_point(pos)
        self.update()

    def wheelEvent(self, event):
        steps = max(-5, min(5, event.angleDelta().y() / 120))
        self.zoom(1.3**steps, event.position())
        event.accept()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#F8FBFA"))
            if not self.plan:
                return
            transform = self.mapping()
            visible = QRectF(
                self.scene_point(QPointF(0, 0)), self.scene_point(QPointF(self.width(), self.height()))
            )
            painter.setWorldTransform(transform)
            painter.setPen(stroke("#BBCBCB", 0.8))
            for bounds, path in self.plan.paths:
                if visible.intersects(bounds):
                    painter.drawPath(path)
            painter.setRenderHint(QPainter.Antialiasing)
            faint = []
            highlighted = []
            frames = []
            for i, item in enumerate(self.plan.items):
                if not item.bounds.intersects(visible):
                    continue
                if item.mark.kind == "图框":
                    rect = transform.mapRect(item.bounds)
                    if rect.width() > 74 and rect.height() > 46 and rect.width() < self.width() * 1.3:
                        frames.append((rect, item.mark.name))
                if i == self.selected or i in self.linked:
                    highlighted.append(i)
                elif item.lines:
                    if item.mark.height * self.scale >= 4.5:
                        self._label(painter, item, False, False)
                    else:
                        faint.append(item.bounds.center())
                elif item.mark.kind == "图块":
                    faint.append(item.bounds.center())
                else:
                    is_frame = item.mark.kind == "图框"
                    painter.setPen(stroke("#28917C" if is_frame else "#B9914A", 1.45 if is_frame else 1.1))
                    painter.drawPolygon(item.polygon)
            if faint:
                painter.setPen(stroke("#7EA2A2", 2))
                painter.drawPoints(faint)
            for i in sorted(highlighted, key=lambda k: k == self.selected):
                item = self.plan.items[i]
                active = i == self.selected
                color = "#D95E1D" if active else "#3177B1"
                if item.lines:
                    self._label(painter, item, True, active)
                else:
                    painter.setPen(stroke(color, 2.7 if active else 2))
                    painter.setBrush(QColor("#18FF8533" if active else "#123177B1"))
                    if item.mark.kind == "图块":
                        painter.drawEllipse(item.bounds)
                    else:
                        painter.drawPolygon(item.polygon)
                    painter.setBrush(Qt.NoBrush)
                if max(item.bounds.width(), item.bounds.height()) * self.scale < 32 or (
                    item.lines and item.mark.height * self.scale < 4.5
                ):
                    painter.setPen(stroke(color, 2.5))
                    painter.setBrush(QColor("#E6FFFFFF"))
                    painter.drawEllipse(item.bounds.center(), 7 / self.scale, 7 / self.scale)
                    painter.setBrush(Qt.NoBrush)
            painter.resetTransform()
            self._scale_bar(painter)
            if frames:
                self._frame_ids(painter, frames)

    def _frame_ids(self, painter, frames):
        font = self.font()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        occupied = []
        for rect, name in frames[:150]:
            box = QRectF(rect.right() - 51, rect.top() + 3, 48, 17)
            if not self.rect().contains(box.toRect()) or any(r.intersects(box) for r in occupied):
                continue
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#DEEDE8"))
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QColor("#266B5D"))
            painter.drawText(box, Qt.AlignCenter, name)
            occupied.append(box)

    def _label(self, p, item, highlight, active):
        mark = item.mark
        if highlight:
            p.setPen(stroke("#D95E1D" if active else "#3177B1", 1.7))
            p.setBrush(QColor("#F6FFF3D9" if active else "#E6E2F2FF"))
            p.drawPolygon(item.polygon)
            p.setBrush(Qt.NoBrush)
        pixels = mark.height * self.scale
        if not 3 <= pixels <= 600:
            return
        p.save()
        p.translate(mark.x, -mark.y)
        p.rotate(-mark.angle)
        p.scale(mark.height / FONT_SIZE, mark.height / FONT_SIZE)
        p.setFont(self.plan.font)
        p.setPen(QColor("#883E13" if active else "#174D81" if highlight else "#304D4C"))
        for i, line in enumerate(item.lines):
            p.drawText(item.offset + QPointF(0, FONT_SIZE + i * ROW_STEP), line)
        p.restore()

    def _scale_bar(self, p):
        length = 92 / self.scale
        base = 10 ** math.floor(math.log10(length))
        value = max(n * base for n in (1, 2, 5) if n * base <= length)
        width = round(self.scale * value)
        y = self.height() - 16
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#EEF8FBFA"))
        p.drawRoundedRect(QRectF(8, y - 30, max(width + 28, 116), 40), 5, 5)
        p.setPen(stroke("#456867", 1.4))
        p.drawLine(18, y, 18 + width, y)
        p.drawLine(18, y - 4, 18, y + 3)
        p.drawLine(18 + width, y - 4, 18 + width, y + 3)
        title = f"{value:g} mm" if value < 1000 else f"{value / 1000:g} m"
        p.drawText(QPointF(18, y - 8), title)
