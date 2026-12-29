# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""桌面界面的图标、图纸示意和颜色。矢量绘制适配 Windows 显示缩放。"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget

GREEN = "#007A66"
INK = "#193331"
MUTED = "#647673"
GOLD = "#E7A03E"
SIDE = "#113836"
WHITE = "#FFFFFF"


def points(*pairs):
    return QPolygonF([QPointF(x, y) for x, y in pairs])


def pen(color, width=1.7):
    return QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def brand(size=48):
    image = QPixmap(size, size)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 48, size / 48)
    p.setPen(Qt.NoPen)
    gradient = QLinearGradient(0, 0, 48, 48)
    gradient.setColorAt(0, QColor("#1CB897"))
    gradient.setColorAt(1, QColor("#00765F"))
    p.setBrush(gradient)
    p.drawRoundedRect(QRectF(1, 1, 46, 46), 12, 12)
    p.setBrush(Qt.NoBrush)
    p.setPen(pen("#F5FFFD", 2.4))
    p.drawPolygon(points((10, 17), (24, 10), (38, 17), (24, 24)))
    p.drawPolyline(points((10, 23), (24, 30), (38, 23)))
    p.drawPolyline(points((10, 29), (24, 36), (30, 33)))
    p.setPen(pen("#FFCC76", 2.8))
    p.drawPolyline(points((32, 29), (35, 32), (40, 26)))
    p.end()
    return image


def app_icon():
    result = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        result.addPixmap(brand(size))
    return result


def icon(name, color=GREEN, size=20):
    # 所有符号共享 24 单位网格。使用大尺寸绘制，避免屏幕缩放后出现锯齿。
    image = QPixmap(size * 3, size * 3)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 8, size / 8)
    p.setPen(pen(color))

    def line(*coords):
        p.drawPolyline(points(*coords))

    def rect(x, y, w, h, r=1.6):
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)

    def circle(x, y, r):
        p.drawEllipse(QPointF(x, y), r, r)

    if name == "home":
        rect(3, 3, 7, 7)
        rect(14, 3, 7, 7)
        rect(3, 14, 7, 7)
        rect(14, 14, 7, 7)
    elif name == "chat":
        path = QPainterPath(QPointF(6, 4))
        path.lineTo(18, 4)
        path.quadTo(21, 4, 21, 7)
        path.lineTo(21, 15)
        path.quadTo(21, 18, 18, 18)
        path.lineTo(11, 18)
        path.lineTo(6, 21)
        path.lineTo(6, 18)
        path.quadTo(3, 18, 3, 15)
        path.lineTo(3, 7)
        path.quadTo(3, 4, 6, 4)
        p.drawPath(path)
        line((7.5, 9), (16.5, 9))
        line((7.5, 13), (13, 13))
    elif name == "library":
        rect(3, 4, 4, 16, 0.8)
        rect(7, 4, 5, 16, 0.8)
        line((14, 6), (18, 5), (22, 19), (18, 20), (14, 6))
        line((3, 16), (7, 16))
        line((7, 8), (12, 8))
    elif name == "clip":
        path = QPainterPath(QPointF(17, 11))
        path.lineTo(10, 18)
        path.cubicTo(5, 23, -1, 16, 4, 11)
        path.lineTo(12, 3)
        path.cubicTo(17, -1, 23, 5, 19, 9)
        path.lineTo(10, 18)
        p.drawPath(path)
        path = QPainterPath(QPointF(15.5, 6.5))
        path.lineTo(9, 13)
        path.cubicTo(7, 15, 9.5, 17, 11.5, 15)
        path.lineTo(18, 8.5)
        p.drawPath(path)
    elif name == "send":
        line((12, 20), (12, 4))
        line((5, 11), (12, 4), (19, 11))
    elif name == "stop":
        p.setBrush(QColor(color))
        rect(6, 6, 12, 12, 2)
    elif name == "compass":
        circle(12, 5, 2.5)
        line((10.5, 7), (4, 21))
        line((13.5, 7), (20, 21))
        p.drawArc(QRectF(2, 0, 20, 17), 218 * 16, 104 * 16)
    elif name == "tools":
        for x, y in ((4, 4), (14, 4), (4, 14)):
            rect(x, y, 6, 6, 1.3)
        line((14, 17), (20, 17))
        line((17, 14), (17, 20))
    elif name == "history":
        p.drawArc(QRectF(3, 3, 18, 18), 162 * 16, -310 * 16)
        line((2, 4), (2, 10), (7, 10))
        line((12, 7), (12, 12), (15, 14))
    elif name in ("checks", "sheet", "file"):
        rect(4, 3, 16, 18, 2)
        if name == "checks":
            for y in (9, 15):
                line((7, y), (8, y + 1), (10, y - 1.4))
                line((13, y), (17, y))
        elif name == "sheet":
            for y in (9, 15):
                line((4, y), (20, y))
            line((10, 9), (10, 21))
        else:
            line((8, 8), (16, 8))
            line((8, 12), (16, 12))
            line((8, 16), (13, 16))
    elif name == "house":
        line((2, 11), (12, 3), (22, 11))
        line((5, 9), (5, 21), (19, 21), (19, 9))
        line((10, 21), (10, 13), (14, 13), (14, 21))
    elif name == "compare":
        line((4, 7), (19, 7), (15, 3))
        line((20, 17), (5, 17), (9, 21))
        line((15, 11), (19, 7))
        line((9, 13), (5, 17))
    elif name == "cube":
        line((3, 7), (12, 2.5), (21, 7), (21, 17), (12, 21.5), (3, 17), (3, 7))
        line((3, 7), (12, 11.5), (21, 7))
        line((12, 11.5), (12, 21.5))
        line((7.5, 4.75), (16.5, 9.25))
    elif name == "rename":
        line((4, 5), (15, 5))
        line((4, 10), (11, 10))
        line((4, 15), (8, 15))
        line((11, 17), (18, 10), (21, 13), (14, 20), (10, 21), (11, 17))
        line((16, 12), (19, 15))
    elif name == "settings":
        for x, y in [(9, 5), (15, 12), (8, 19)]:
            line((3, y), (x - 2.5, y))
            circle(x, y, 2.5)
            line((x + 2.5, y), (21, y))
    elif name == "help":
        circle(12, 12, 9.3)
        path = QPainterPath(QPointF(9, 9))
        path.cubicTo(9, 5, 16, 5, 15, 10)
        path.cubicTo(14, 12, 12, 11, 12, 14)
        p.drawPath(path)
        p.drawPoint(QPointF(12, 17))
    elif name == "lock":
        rect(5, 10, 14, 11, 2)
        p.drawArc(QRectF(8, 3, 8, 9), 0, 180 * 16)
        line((8, 7), (8, 10))
        line((16, 7), (16, 10))
        line((12, 14), (12, 17))
    elif name == "company":
        rect(4, 3, 11, 18, 1)
        line((15, 9), (20, 9), (20, 21), (3, 21))
        for i in (8, 11):
            for j in (7, 11, 15):
                p.drawPoint(QPointF(i, j))
    elif name == "customer":
        circle(12, 7.5, 4.2)
        path = QPainterPath(QPointF(4, 21))
        path.cubicTo(4, 12, 20, 12, 20, 21)
        p.drawPath(path)
    elif name == "plus":
        line((5, 12), (19, 12))
        line((12, 5), (12, 19))
    elif name == "folder":
        line((2.5, 19.5), (2.5, 5), (9, 5), (11, 7.5), (20, 7.5), (20, 11))
        p.drawPolygon(points((2.5, 19.5), (5.5, 11), (22, 11), (19, 19.5)))
    elif name == "search":
        circle(10, 10, 6.6)
        line((15, 15), (21, 21))
    elif name == "logo":
        rect(3, 4, 18, 16, 2)
        circle(9, 9, 1.5)
        line((4, 18), (9, 13), (12, 16), (16, 11), (21, 16))
    elif name == "run":
        line((12, 3), (12, 15))
        line((7, 10), (12, 15), (17, 10))
        line((4, 15), (4, 20), (20, 20), (20, 15))
    elif name == "x":
        line((6, 6), (18, 18))
        line((6, 18), (18, 6))
    elif name == "ok":
        circle(12, 12, 9.5)
        line((7.5, 12), (10.5, 15), (16.5, 9))
    elif name == "warning":
        p.drawPolygon(points((12, 3), (22, 20), (2, 20)))
        line((12, 9), (12, 13))
        p.drawPoint(QPointF(12, 16.5))
    elif name == "copy":
        rect(8, 8, 12, 13, 2)
        line((5, 16), (3, 16), (3, 3), (15, 3), (15, 5))
    elif name == "sample":
        p.drawPolygon(points((3, 7), (12, 3), (21, 7), (12, 11)))
        line((3, 7), (3, 16), (12, 21), (21, 16), (21, 7))
        line((12, 11), (12, 21))
    elif name == "back":
        line((10, 5), (3, 12), (10, 19))
        line((3, 12), (21, 12))
    elif name == "play":
        p.drawPolygon(points((6, 4), (20, 12), (6, 20)))
    elif name == "check":
        line((4, 12), (10, 18), (20, 6))
    p.end()
    return QIcon(image)


class PlanPicture(QWidget):
    """三格立柜轴测图与尺寸线。"""

    def sizeHint(self):
        return QSize(136, 112)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        scale = min(self.width() / 136, self.height() / 112)
        p.translate((self.width() - 136 * scale) / 2, (self.height() - 112 * scale) / 2)
        p.scale(scale, scale)

        def line(color, *coords, weight=1.0):
            p.setPen(pen(color, weight))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(points(*coords))

        def face(color, *coords):
            p.setPen(pen("#247F71", 1.25))
            p.setBrush(QColor(color))
            p.drawPolygon(points(*coords))

        # 工程图纸底网
        for i in range(10):
            x = 8 + 13 * i
            for j in range(8):
                y = 10 + 13 * j
                p.setPen(pen("#C6E3DC", 1.7))
                p.drawPoint(QPointF(x, y))
        p.setBrush(QColor("#D8EDE7"))
        p.setPen(Qt.NoPen)
        p.drawPolygon(points((14, 69), (49, 51), (117, 81), (80, 100)))
        face("#D4F2E8", (25, 22), (51, 10), (111, 34), (85, 47))
        face("#8FCEBC", (85, 47), (111, 34), (111, 77), (85, 90))
        face("#FFFFFF", (25, 22), (85, 47), (85, 90), (25, 65))
        line("#358876", (45, 31), (45, 73), weight=1.25)
        line("#358876", (65, 39), (65, 81), weight=1.25)
        line("#358876", (25, 44), (45, 52), weight=1.25)
        line("#358876", (65, 60), (85, 68), weight=1.25)
        line("#66AA9E", (25, 60), (85, 85))
        for x, y in [(39, 37), (39, 55), (59, 61), (71, 56), (71, 71)]:
            line("#1B7465", (x, y), (x, y + 4), weight=1.5)
        line(GOLD, (18, 25), (18, 68))
        line(GOLD, (14, 27), (22, 23))
        line(GOLD, (14, 70), (22, 66))
        line(GOLD, (23, 75), (83, 100))
        line(GOLD, (20, 77), (26, 72))
        line(GOLD, (80, 103), (86, 98))
        line("#358876", (96, 28), (111, 21))
        line("#358876", (111, 17), (111, 25))
        p.end()
