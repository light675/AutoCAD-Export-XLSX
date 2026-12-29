# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""设计工作台的视觉规范与可缩放的木作轴测图。"""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from desktop_visuals import points

STYLE = """
QWidget#studio {background:#F9FBFA;}
QFrame#sidebar {background:#123936;}
QFrame#studioTop {background:#F9FBFA; border-bottom:1px solid #E5ECE9;}
QFrame#draftBox {background:white; border:1px solid #C8DAD5; border-radius:18px;}
QFrame#draftBox[focus="true"] {border-color:#459F8C;}
QFrame#controls {background:#F0F4F3; border-radius:10px;}
QFrame#bubble {background:#DFF1EB;border-radius:14px;}
QFrame#answer {background:white; border:1px solid #DAE6E2; border-radius:15px;}
QFrame#snapshot {background:#142131;border-radius:10px;}
QFrame#answerLine {background:#E4ECE9; max-height:1px;}
QScrollArea#dialogue, QScrollArea#dialogue > QWidget > QWidget {border:none; background:#F9FBFA;}
QLabel#studioHero {font-size:29px; font-weight:700;color:#153B36;}
QLabel#introCaption {font-size:15px; color:#58736D;}
QLabel#stepTitle {font-size:16px;font-weight:600;color:#18453C;}
QLabel#answerText {font-size:15px;color:#213F3A;}
QLabel#soft {font-size:13px;color:#58726C;}
QLabel#statusAlert {font-size:13px; color:#8A5714; background:#FFF2D9; padding:6px 10px; border-radius:7px;}
QLabel#statusLight {font-size:13px; font-weight:600; color:#066F5A;background:#E4F4EE;padding:5px 10px; border-radius:6px;}
QLabel#historyHeader {color:#9FC8BE; font-size:12px;font-weight:500;}
QLabel#historyEmpty {color:#97B9B1; font-size:13px;}
QLabel#brand {font-size:20px;}
QPushButton#nav {height:46px;min-height:35px;padding:0 13px; font-size:15px;}
QPushButton#nav:checked {background:#21665B;}
QPushButton#newChat {background:#194540; border:1px solid #407068; border-radius:8px;color:#E9FAF4;font-size:14px;min-height:36px;}
QPushButton#newChat:hover {background:#256259;}
QPushButton#newChat:disabled {color:#80A69E;background:#153E3B;}
QPushButton#sideAction {background:transparent; color:#C3DBD6; text-align:left; min-height:32px; padding:0 10px; border:0; font-size:13px;}
QPushButton#sideAction:hover {background:#204B47;color:white;}
QPushButton#sideAction:disabled {color:#80A69E;}
QPushButton#sideAction::menu-indicator, QPushButton#studioAction::menu-indicator {image:none;width:0;}
QListWidget#history {border:none; background:transparent; outline:0; color:#CBE2DC; font-size:13px;padding:0;}
QListWidget#history::item {padding:7px 6px; border:0;border-radius:7px;margin-bottom:2px;}
QListWidget#history::item:selected {background:#255049;color:white;}
QListWidget#history::item:hover {background:#20504A;}
QListWidget#history QScrollBar::handle:vertical {background:#3C655E;}
QPushButton#studioAction {background:transparent; border:none; color:#345952;font-size:14px;min-height:33px;padding:0 10px;}
QPushButton#studioAction:hover {background:#E9F3EF;}
QPushButton#compactAction {background:#FFFFFF; border:1px solid #D9E4E1; border-radius:9px;padding:0 12px;color:#365D55;font-size:13px;min-height:34px;}
QPushButton#compactAction:hover {border-color:#82BCAE; background:#F0F9F6;}
QPushButton#mode {color:#57726C;background:transparent;border:1px solid transparent;border-radius:8px;min-height:32px;padding:0 13px;font-size:14px;}
QPushButton#mode:checked {color:#006B58;border:1px solid #DCE6E2;background:white;font-weight:600;}
QPushButton#mode:hover:!checked {color:#0F5A4B;background:#E5EEEB;}
QPlainTextEdit#prompt {background:white;border:0;padding:3px; font-size:16px; color:#183C34; placeholder-text-color:#78908B;}
QPushButton#send {background:#007A66;color:white; min-height:38px;max-height:38px;min-width:38px;max-width:38px;border:0; border-radius:19px; padding:0;}
QPushButton#send:hover {background:#005E4E;}
QPushButton#send:disabled {background:#B1CFC6;}
QPushButton#attachment {color:#1B675A;background:#ECF7F3;border:1px solid #CDEAE0;font-size:13px;min-height:31px;padding:0px 10px;}
QPushButton#attachment:hover {background:#DDF0E9;}
QPushButton#attachment:disabled,QPushButton#studioAction:disabled,QPushButton#compactAction:disabled,QPushButton#mode:disabled {color:#80928E;}
QMenu {background:white; border:1px solid #D5E4DF; padding:6px;}
QMenu::item {padding:9px 18px 9px 26px; border-radius:5px;}
QMenu::item:selected {background:#E8F5F0;color:#006855;}
QMenu::separator {height:1px; background:#E0EAE7; margin:5px;}
QDialog#studioDialog {background:#FAFCFB;}
QTabWidget#studioTabs::pane {border:1px solid #DBE6E2;background:white;border-radius:7px;}
QTabWidget#studioTabs QTabBar::tab {background:#EFF4F2; padding:8px 15px; color:#486660; border:1px solid #E4ECEA;}
QTabWidget#studioTabs QTabBar::tab:selected {background:white;color:#00715E;}
QTextBrowser#evidence {background:white;color:#23433E;font-size:14px;padding:14px;border:none;}
"""


class CabinetFigure(QWidget):
    """以同一投影绘制面板、空腔、分格与尺寸界线，尺寸仅用于欢迎页示意。"""

    def __init__(self):
        super().__init__()
        self.setAccessibleName("带尺寸界线的木作柜体示意")
        self.setFixedHeight(170)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        scale = min(self.width() / 360, self.height() / 180)
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(scale, scale)
        p.translate(-180, -90)
        for x in range(12, 356, 12):
            for y in range(12, 171, 12):
                fade = max(0, 1 - ((x - 180) / 180) ** 2 - ((y - 88) / 95) ** 2)
                p.setPen(QPen(QColor(77, 145, 128, round(90 * fade)), 1.35))
                p.drawPoint(QPointF(x, y))

        def iso(x, y, z):
            return (89 + x + y * 0.77, 109 + 0.255 * x - 0.48 * y - z)

        def face(vertices, color, stroke="#247064", width=1.25):
            p.setPen(QPen(QColor(stroke), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(QColor(color))
            p.drawPolygon(points(*(iso(*v) for v in vertices)))

        def edge(a, b, color="#2D7869", width=1.0):
            p.setPen(QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(*a), QPointF(*b))

        def front(x0, x1, z0, z1, color, depth=0):
            face([(x0, depth, z0), (x1, depth, z0), (x1, depth, z1), (x0, depth, z1)], color)

        def shelf(z):
            face([(0, 0, z), (133, 0, z), (133, 56, z), (0, 56, z)], "#F5FCF8")

        def side(x, color):
            face([(x, 0, 0), (x, 56, 0), (x, 56, 78), (x, 0, 78)], color)

        face([(-3, -6, -3), (144, -6, -3), (144, 68, -3), (-3, 68, -3)], "#E4F0EB", "#E4F0EB")
        front(0, 133, 0, 78, "#9BCABB", 56)
        side(0, "#D1EAE1")
        shelf(0)
        side(44, "#A5D0C2")
        front(44, 91, 0, 78, "#89BAAB", 56)
        for z in (22, 47):
            face([(44, 0, z), (91, 0, z), (91, 56, z), (44, 56, z)], "#E1F3ED")
            front(44, 91, z - 2.2, z, "#C3E1D5")
        side(91, "#C3E2D6")
        side(133, "#B8DBCE")
        front(0, 133, 0, 5, "#B0D3C7")
        front(0, 44, 5, 78, "#E4F3EC")
        front(91, 133, 5, 78, "#F8E7CE")
        for x in (39, 96):
            edge(iso(x, 0, 32), iso(x, 0, 48), "#276D60", 2.1)
        front(0, 133, 76, 78, "#CBE7DD")
        shelf(78)
        for x in (0, 44, 91, 133):
            edge(iso(x, 0, 76), iso(x, 0, 5))
        for x in (0, 133):
            edge(iso(x, 0, -3), iso(x, 0, -20), "#6CA798", 0.75)
            a, b = iso(x, 0, -15)
            edge((a - 2, b + 2), (a + 2, b - 2), "#29806F", 1.1)
        edge(iso(-6, 0, -15), iso(139, 0, -15), "#6CA798", 0.8)
        for z in (0, 78):
            edge(iso(-24, 0, z), iso(-3, 0, z), "#81AB9F", 0.75)
            a, b = iso(-19, 0, z)
            edge((a - 2, b + 2), (a + 2, b - 2), "#29806F", 1.1)
        edge(iso(-19, 0, -4), iso(-19, 0, 82), "#6CA798", 0.8)
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        for x, y, angle, text in [(154, 141, 14.3, "1 200"), (69, 65, -90, "720")]:
            p.save()
            p.translate(x, y)
            p.rotate(angle)
            box = QRectF(-17, -7, 34, 14)
            p.fillRect(box, QColor("#F9FBFA"))
            p.setPen(QColor("#408879"))
            p.drawText(box, Qt.AlignCenter, text)
            p.restore()
        p.end()
