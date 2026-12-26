# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""复核底图。图像中的文字框和用户选区都使用原始页面像素记录。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView, QRubberBand


class SheetImage(QGraphicsView):
    selected = Signal(tuple)
    cancelled = Signal()

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#E4ECEB"))
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setFrameShape(QFrame.NoFrame)
        self.setMinimumHeight(100)
        self.mark = None
        self.references = []
        self._drawing = False
        self._start = None
        self._band = QRubberBand(QRubberBand.Rectangle, self.viewport())
        self.follow = True

    def load(self, path: Path, page):
        reader = QImageReader(str(path), b"jpg")
        reader.setAutoDetectImageFormat(False)
        size = reader.size()
        if not size.isValid() or size.width() * size.height() > 32_000_000:
            raise ValueError("未找到对应的有效预览图，请保持扫描复核文件夹完整。")
        pixmap = QPixmap.fromImage(reader.read())
        if pixmap.isNull():
            raise ValueError("预览图片已移动或无法打开，请重新导出扫描件。")
        self.set_selecting(False)
        self.references.clear()
        self.scene().clear()
        self.paper = self.scene().addPixmap(pixmap)
        self.setSceneRect(QRectF(pixmap.rect()))
        self.sx, self.sy = pixmap.width() / page["像素宽"], pixmap.height() / page["像素高"]
        pen = QPen(QColor("#008663"), 2)
        pen.setCosmetic(True)
        self.mark = self.scene().addRect(QRectF(), pen, QColor(24, 193, 138, 36))
        self.fit()

    def area_pixmap(self, rect):
        x, y, right, bottom = rect
        region = QRectF(self.sx * x, self.sy * y, self.sx * (right - x), self.sy * (bottom - y))
        return self.paper.pixmap().copy(region.toAlignedRect())

    def box(self, info):
        return QRectF(
            info["左"] * self.sx,
            info["上"] * self.sy,
            (info["右"] - info["左"]) * self.sx,
            (info["下"] - info["上"]) * self.sy,
        )

    def focus_line(self, info, links=()):
        for item in self.references:
            self.scene().removeItem(item)
        self.references.clear()
        pen = QPen(QColor("#2366BC"), 2)
        pen.setStyle(Qt.DashLine)
        pen.setCosmetic(True)
        for link in links:
            item = self.scene().addRect(self.box(link).adjusted(-2, -2, 2, 2), pen, QColor(54, 121, 210, 27))
            self.references.append(item)
        self.mark.setRect(self.box(info).adjusted(-3, -3, 3, 3))
        if not self.follow:
            self.ensureVisible(self.mark, 8, 12)

    def fit(self):
        if self.mark:
            self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)
        self.follow = True

    def detail(self):
        if self.mark:
            bounds = self.mark.rect()
            gap = max(15, bounds.height() * 1.4)
            for mark in self.references:
                bounds = bounds.united(mark.rect())
            self.fitInView(bounds.adjusted(-gap, -gap, gap, gap), Qt.KeepAspectRatio)
            self.follow = False

    def wheelEvent(self, event):
        factor = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        if 0.03 <= self.transform().m11() * factor <= 12:
            self.follow = False
            self.scale(factor, factor)
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "follow", False):
            self.fit()

    def set_selecting(self, enabled):
        self._drawing = enabled
        self._start = None
        self._band.hide()
        self.setDragMode(QGraphicsView.NoDrag if enabled else QGraphicsView.ScrollHandDrag)
        self.viewport().setCursor(Qt.CrossCursor if enabled else Qt.OpenHandCursor)

    def mousePressEvent(self, event):
        if not self._drawing:
            return super().mousePressEvent(event)
        if event.button() == Qt.RightButton:
            self.cancelled.emit()
            return
        if event.button() == Qt.LeftButton:
            self._start = event.position().toPoint()
            self._band.setGeometry(QRect(self._start, self._start))
            self._band.show()

    def mouseMoveEvent(self, event):
        if self._start is None:
            return super().mouseMoveEvent(event)
        self._band.setGeometry(QRect(self._start, event.position().toPoint()).normalized())

    def mouseReleaseEvent(self, event):
        if self._start is None or event.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        rect = QRect(self._start, event.position().toPoint()).normalized()
        self._band.hide()
        self._start = None
        visible = self.mapToScene(rect).boundingRect().intersected(self.sceneRect())
        if visible.width() < 16 or visible.height() < 6:
            return
        self.selected.emit(
            (
                round(visible.left() / self.sx),
                round(visible.top() / self.sy),
                round(visible.right() / self.sx),
                round(visible.bottom() / self.sy),
            )
        )

    def keyPressEvent(self, event):
        if self._drawing and event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(event)
