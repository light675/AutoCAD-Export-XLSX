# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""试画前的墙面定位预览。使用与制图相同的毫米制几何。"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from drawing.millwork.plan import fmt
from drawing.millwork.views import PENS, overview


class WallSketch(QWidget):
    def __init__(self):
        super().__init__()
        self.view = None
        self.selected = None
        self.setMinimumSize(140, 116)
        self.setAccessibleName("待试画构件在墙面的位置")

    def display(self, plan, key, code=None):
        unit = next((u for u in plan.units if u.key == key), None)
        self.view = overview(plan, plan.walls[unit.wall]) if unit else None
        self.selected = (
            [p.box for p in unit.positions if p.code == code] if code and unit else [unit.box] if unit else []
        )
        self.update()

    def paintEvent(self, _):
        if not self.view:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        v = self.view
        s = min((self.width() - 56) / v.w, (self.height() - 75) / v.h)
        left = 0.5 * (self.width() - s * v.w)
        top = 0.5 * (self.height() - s * v.h)

        def point(x, y):
            return QPointF(left + x * s, top + (v.h - y) * s)

        def frame(r):
            return QRectF(point(r.x, r.top), point(r.right, r.z))

        c = QRectF(left, top, v.w * s, v.h * s)
        p.setPen(QPen(QColor("#455D68"), 1.3))
        p.setBrush(QColor("#FBFCFC"))
        p.drawRect(c)
        for mark in v.marks:
            _, edge, fill = PENS[mark.pen]
            p.setPen(QPen(QColor("#" + edge), 0.85))
            p.setBrush(QColor("#" + fill))
            p.drawRect(frame(mark.box))
            if mark.hinge:
                p.setPen(QPen(QColor("#608D88"), 0.8, Qt.DashLine))
            for a, b in v.edges(mark):
                p.drawLine(point(*a), point(*b))
        p.setPen(QPen(QColor("#007B61"), 2.1))
        p.setBrush(QColor(0, 147, 114, 23))
        for selected in self.selected:
            p.drawRect(frame(selected))
        p.setPen(QColor("#173F3D"))
        f = QFont(self.font())
        f.setPixelSize(13)
        f.setBold(True)
        p.setFont(f)
        title = p.fontMetrics().elidedText(v.title, Qt.ElideRight, self.width() - 10)
        p.drawText(QRectF(0, top - 32, self.width(), 22), Qt.AlignCenter, title)
        p.setPen(QColor("#526D70"))
        f.setBold(False)
        f.setPixelSize(12)
        p.setFont(f)
        p.drawText(
            QRectF(0, c.bottom() + 5, self.width(), 26),
            Qt.AlignCenter,
            f"墙宽 {fmt(v.w)}    净高 {fmt(v.h)} mm",
        )
        p.end()
