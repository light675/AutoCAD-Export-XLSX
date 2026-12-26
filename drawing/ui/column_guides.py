# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""表格分隔线以原图坐标保存。窗口缩放或纵向滚动不改变列位置。"""

from __future__ import annotations

from bisect import bisect_left

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QScrollArea, QWidget

from drawing.scans.grid import MAX_COLUMNS, Layout

PAD = 23


class ColumnGuides(QWidget):
    edited = Signal(object)
    row_clicked = Signal(int)

    def __init__(self, pixmap, rect):
        super().__init__()
        self.setMouseTracking(True)
        self.rect_px = rect
        self.picture = pixmap
        self.current = Layout((), ("",))
        self.band = None
        self.drag = None
        self.bounds = []
        self.setMinimumWidth(220)

    def reset(self, columns):
        self.current = columns
        self.drag = None
        self.update()

    def set_width(self, width):
        width = max(220, width)
        height = max(26, round(width * self.picture.height() / max(1, self.picture.width())))
        self.setFixedSize(width, PAD + height + 1)

    @property
    def sx(self):
        return self.width() / (self.rect_px[2] - self.rect_px[0])

    @property
    def sy(self):
        return (self.height() - PAD - 1) / (self.rect_px[3] - self.rect_px[1])

    def scene_x(self, x):
        return (x - self.rect_px[0]) * self.sx

    def scene_y(self, y):
        return PAD + (y - self.rect_px[1]) * self.sy

    def highlight(self, rect):
        self.band = rect
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#DDEEEA"))
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(0, PAD, self.width(), self.height() - PAD - 1, self.picture)
        if self.band:
            top, bottom = self.scene_y(self.band[1]), self.scene_y(self.band[3])
            p.fillRect(QRectF(0, top, self.width(), bottom - top), QColor(31, 156, 128, 52))
        cuts = self.current.cuts
        last = 0
        for i, edge in enumerate((*cuts, self.rect_px[2])):
            x = round(self.scene_x(edge))
            color = QColor("#087362") if self.current.names[i] else QColor("#667D79")
            p.setPen(color)
            title = self.current.names[i].replace("(mm)", "") or "忽略"
            number = chr(ord("A") + i)
            caption = f"{number}   {title}" if x - last > 92 else number
            p.drawText(last, 0, max(1, x - last), PAD, Qt.AlignCenter, caption)
            if i < len(cuts):
                p.setPen(QPen(QColor("#C66B15" if i == self.drag else "#057965"), 2))
                p.drawLine(x, 0, x, self.height())
                p.drawLine(x - 3, PAD - 5, x + 3, PAD - 5)
            last = x
        p.end()

    def _hit(self, px):
        return next((i for i, x in enumerate(self.current.cuts) if abs(self.scene_x(x) - px) < 7), None)

    def _original_x(self, px):
        return self.rect_px[0] + round(px / self.sx)

    def _apply(self, cuts, names, units):
        self.reset(Layout(tuple(cuts), tuple(names), tuple(units)))
        self.edited.emit(self.current)

    def mousePressEvent(self, event):
        pos = event.position()
        i = self._hit(pos.x())
        if event.button() == Qt.LeftButton:
            self.drag = i
            if i is None:
                row = next(
                    (
                        k
                        for k, b in enumerate(self.bounds)
                        if self.scene_y(b[1]) <= pos.y() <= self.scene_y(b[3])
                    ),
                    None,
                )
                if row is not None:
                    self.row_clicked.emit(row)
        elif event.button() == Qt.RightButton and i is not None:
            layout = self.current
            cuts = list(layout.cuts)
            units = list(layout.units or ("",) * len(layout.names))
            names = list(layout.names)
            cuts.pop(i)
            # 两列合并后不保留互相冲突的单位或字段。
            if names[i] and names[i + 1]:
                names[i], units[i] = "", ""
            elif names[i + 1]:
                names[i], units[i] = names[i + 1], units[i + 1]
            names.pop(i + 1)
            units.pop(i + 1)
            self._apply(cuts, names, units)

    def mouseDoubleClickEvent(self, event):
        x = event.position().x()
        if event.button() != Qt.LeftButton or self._hit(x) is not None or not 8 < x < self.width() - 8:
            return
        layout = self.current
        if len(layout.names) >= MAX_COLUMNS:
            return
        cuts = list(layout.cuts)
        names = list(layout.names)
        units = list(layout.units or ("",) * len(names))
        original = self._original_x(x)
        i = bisect_left(cuts, original)
        if original in cuts or not self.rect_px[0] < original < self.rect_px[2]:
            return
        cuts.insert(i, original)
        names.insert(i + 1, "")
        units.insert(i + 1, "")
        self._apply(cuts, names, units)

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if self.drag is None:
            self.setCursor(Qt.SplitHCursor if self._hit(x) is not None else Qt.PointingHandCursor)
            return
        cuts = list(self.current.cuts)
        left = cuts[self.drag - 1] if self.drag else self.rect_px[0]
        right = cuts[self.drag + 1] if self.drag + 1 < len(cuts) else self.rect_px[2]
        margin = max(1, min((right - left) // 3, round(14 / self.sx)))
        cuts[self.drag] = max(left + margin, min(right - margin, self._original_x(x)))
        self.current = Layout(tuple(cuts), self.current.names, self.current.units)
        self.update()

    def mouseReleaseEvent(self, event):
        if self.drag is not None:
            self.drag = None
            self.edited.emit(self.current)
            self.update()


class GuideView(QScrollArea):
    def __init__(self, picture: QPixmap, rect):
        super().__init__()
        self.editor = ColumnGuides(picture, rect)
        self.setWidget(self.editor)
        self.setMinimumHeight(90)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setAlignment(Qt.AlignHCenter | Qt.AlignTop)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.editor.set_width(self.viewport().width())

    def select(self, rect):
        self.editor.highlight(rect)
        if rect:
            y = round(self.editor.scene_y((rect[1] + rect[3]) / 2))
            self.ensureVisible(0, y, 0, min(60, self.viewport().height() // 3))
