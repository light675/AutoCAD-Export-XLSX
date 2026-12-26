# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可旋转、缩放、分解和点选的柜体视图。拖拽时降低显示分辨率，静止时超采样。"""

from __future__ import annotations

import math
from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from drawing.cabinet.render import Camera, View, render


class Canvas(QWidget):
    picked = Signal(str)
    cameraChanged = Signal(object)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(210, 160)
        self.setCursor(Qt.OpenHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("三维柜体预览，拖动旋转，右键拖动平移，滚轮缩放，双击复位")
        self.camera = Camera()
        self.view: View | None = None
        self.image = QImage()
        self.panels = []
        self.fit_panels = None
        self.marks = {}
        self.show_doors = False
        self.show_back = True
        self.spread = 0
        self.swing = 0
        self.moving_door = None
        self.down = None
        self.refine = QTimer(self)
        self.refine.setSingleShot(True)
        self.refine.setInterval(150)
        self.refine.timeout.connect(self.refresh)
        self.queue = QTimer(self)
        self.queue.setSingleShot(True)
        self.queue.setInterval(18)
        self.queue.timeout.connect(lambda: self.refresh(fast=True))

    def set_data(self, panels, marks):
        self.panels = panels
        self.marks = marks
        self.invalidate()

    def invalidate(self):
        if not self.queue.isActive():
            self.queue.start()
        self.refine.start()

    def refresh(self, fast=False):
        if not self.panels or not self.isVisible():
            return
        target = 560 if fast else 1480
        ratio = min(1.0 if fast else 2.0, target / max(self.width(), self.height()))
        w, h = max(1, int(self.width() * ratio)), max(1, int(self.height() * ratio))
        self.view = render(
            self.panels,
            w,
            h,
            camera=self.camera,
            fit_panels=self.fit_panels,
            marks=self.marks,
            show_doors=self.show_doors,
            show_back=self.show_back,
            spread=self.spread,
            swing=self.swing,
            moving_door=self.moving_door,
        )
        data = self.view.image.tobytes()
        self.image = QImage(data, w, h, w * 3, QImage.Format_RGB888).copy()
        self.update()

    def follow(self, camera):
        self.camera = camera
        self.invalidate()

    def reset_camera(self):
        self.camera = Camera()
        self.cameraChanged.emit(self.camera)
        self.invalidate()

    def projection(self, value):
        self.camera = Camera(*value)
        self.cameraChanged.emit(self.camera)
        self.invalidate()

    def showEvent(self, event):
        super().showEvent(event)
        self.invalidate()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.invalidate()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#F6F9F8"))
        if not self.image.isNull():
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawImage(self.rect(), self.image)
        painter.setRenderHint(QPainter.Antialiasing)
        self._axes(painter)
        painter.end()

    def _axes(self, painter):
        x, y = 45.0, self.height() - 44.0
        origin = QPointF(x, y)
        right, up, _ = self.camera.axes
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 216))
        painter.drawRoundedRect(QRectF(5, y - 38, 80, 76), 10, 10)
        for k, (axis, color) in enumerate(zip("XYZ", ("#B84943", "#127B62", "#356DA2"))):
            if math.hypot(right[k], up[k]) < 0.05:
                continue
            painter.setPen(QPen(QColor(color), 2))
            p = QPointF(x + 22 * right[k], y - 22 * up[k])
            painter.drawLine(origin, p)
            rect = QRectF(x - 7 + 30 * right[k], y - 9 - 30 * up[k], 14, 18)
            painter.drawText(rect, Qt.AlignCenter, axis)

    def mousePressEvent(self, event):
        self.down = event.position()
        self.initial = self.camera
        self.pan = event.button() != Qt.LeftButton
        self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.down is None:
            return
        diff = event.position() - self.down
        if self.pan:
            x, y = self.initial.offset
            self.camera = replace(
                self.initial, offset=(x + diff.x() / self.width(), y + diff.y() / self.height())
            )
        else:
            self.camera = replace(
                self.initial,
                azimuth=(self.initial.azimuth - diff.x() * 0.5) % 360,
                elevation=min(90, max(-90, self.initial.elevation + diff.y() * 0.5)),
            )
        self.cameraChanged.emit(self.camera)
        self.invalidate()

    def mouseReleaseEvent(self, event):
        if self.down is None:
            return
        point = event.position()
        if (point - self.down).manhattanLength() < 4 and not self.pan and self.view is not None:
            w, h = self.view.image.size
            found = self.view.pick(int(point.x() * w / self.width()), int(point.y() * h / self.height()))
            self.picked.emit(found.code if found else "")
        self.down = None
        self.setCursor(Qt.OpenHandCursor)
        self.invalidate()

    def mouseDoubleClickEvent(self, event):
        self.down = None
        self.setCursor(Qt.OpenHandCursor)
        self.reset_camera()

    def wheelEvent(self, event):
        direction = 1.12 if event.angleDelta().y() > 0 else 1 / 1.12
        self.camera = replace(self.camera, zoom=max(0.25, min(8, self.camera.zoom * direction)))
        self.cameraChanged.emit(self.camera)
        self.invalidate()
        event.accept()
