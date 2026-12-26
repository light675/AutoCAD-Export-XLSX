# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""桌面界面共用样式和基础控件。"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from desktop_visuals import GREEN, WHITE, icon, pen, points

STYLE = """
QWidget {color: #1B3533; font-family: "Microsoft YaHei UI","Microsoft YaHei","Segoe UI"; font-size: 14px;}
QMainWindow, QWidget#canvas, QWidget#page {background: #F3F6F6;}
QFrame#sidebar {background: #113836;}
QFrame#footer {background: white; border-top: 1px solid #DAE4E3;}
QFrame#card {background: white; border: 1px solid #DCE6E4; border-radius: 13px;}
QFrame#drop {background: #F4FBF9; border: 1.5px dashed #78B4A9; border-radius: 12px;}
QFrame#drop[over="true"] {background: #DCF5EE; border-color: #007A66;}
QFrame#line {background: #E0E9E7; max-height: 1px;}
QLabel {background: transparent; border: none;}
QLabel#brand {color: #FFFFFF; font-size: 21px; font-weight: 700; }
QLabel#brandSub {color: #9EC5BF; font-size: 11px; letter-spacing: 1px;}
QLabel#navSmall {color:#93BBB4; font-size: 12px;}
QLabel#heading {font-size: 24px; font-weight: 700; color: #132F2E;}
QLabel#h2 {font-size: 17px; font-weight: 700; color: #1A3533;}
QLabel#lead {font-size: 16px; font-weight: 600;}
QLabel#detail {font-size: 14px; color: #405755;}
QLabel#note {color: #697E7B; font-size: 13px;}
QLabel#small {color: #647975; font-size: 12px;}
QLabel#field {color: #3C514F; font-size: 13px; font-weight: 500;}
QLabel#good {color:#00775D;font-size:13px;}
QLabel#warning {color:#955407; background:#FFF4DC; border-radius: 6px; padding: 7px 12px; font-size:13px;}
QLabel#tag {color: #00765F; background:#E1F3ED; border-radius: 5px; font-size:12px; padding: 4px 8px;}
QLabel#stat {font-family:"Segoe UI","Microsoft YaHei UI";font-size:26px; font-weight:600;}
QPushButton {background: #FFFFFF; color: #1F4945; border: 1px solid #D1DEDC; border-radius: 7px; padding: 0px 14px;min-height: 35px; font-weight:500;}
QPushButton:hover {background: #EDF8F5; border-color:#8BBDB3;}
QPushButton:pressed {background: #DDEFEA;}
QPushButton:focus {border: 1px solid #179F88;}
QPushButton:disabled {background: #F2F5F4; color: #91A7A2; border-color:#E4EBEA;}
QPushButton#primary, QPushButton#run {background: #007A66; color: white; border:1px solid #007A66;font-weight:600;}
QPushButton#run {font-size:16px; padding: 0 24px; min-height:43px; border-radius:9px;}
QPushButton#primary:hover, QPushButton#run:hover {background:#006352; border-color:#006352;}
QPushButton#primary:pressed, QPushButton#run:pressed {background:#004D40;}
QPushButton#primary:disabled, QPushButton#run:disabled {background:#AACAC2;border-color:#AACAC2;color:white;}
QPushButton#nav {text-align:left;color:#C8DFDA;background:transparent;border:none;min-height:46px;border-radius:9px;padding:0 14px;font-size:15px;}
QPushButton#nav:hover {background:#204B47;}
QPushButton#nav:checked {background:#226057; color:#FFFFFF; font-weight:600;}
QPushButton#nav:disabled {color:#88A9A5;}
QPushButton#flat, QPushButton#bare {background:transparent; border:none;min-height:28px;color:#007864;font-size:13px;padding:0 6px;}
QPushButton#bare {color:#58706D;}
QPushButton#flat:hover, QPushButton#bare:hover {background:#E5F5F0;}
QPushButton#flat:disabled, QPushButton#bare:disabled {color:#9BADAA;}
QPushButton#tab {background:#F1F5F4; color:#526866; border:0px; min-height:33px; padding:0 12px; font-size:13px;}
QPushButton#tab:checked {background:#DFF3EC;color:#006451;font-weight:600;}
QPushButton#danger {color:#AA3E32;background:#FFF7F6; border-color:#F3C5BF;}
QLineEdit, QComboBox, QPlainTextEdit {background:#FFFFFF;border:1px solid #CBD9D7; border-radius:7px;
 padding:0px 10px; min-height:36px; selection-background-color:#C2E8DE; selection-color:#183532; color:#162F2D;}
QLineEdit, QPlainTextEdit {placeholder-text-color:#8C9E9C;}
QLineEdit:hover, QComboBox:hover, QPlainTextEdit:hover {border-color:#83B5AC;}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {border:1px solid #007F6B; background:#FCFFFE;}
QLineEdit:disabled, QComboBox:disabled {color:#98A8A6;background:#F5F7F7;}
QComboBox {padding-right:22px;}
QComboBox::drop-down {width:25px; border:0;}
QComboBox::down-arrow {image:none;}
QComboBox QAbstractItemView {background:#FFFFFF;border:1px solid #D3DEDC;color:#192D2B;outline:0;selection-background-color:#E5F4F1;selection-color:#006C59;}
QCheckBox {spacing:7px;color:#48615F;font-size:13px;}
QCheckBox::indicator {height:15px;width:15px;}
QScrollArea, QScrollArea > QWidget > QWidget {background:transparent;border:none;}
QScrollBar:vertical {background:transparent;width:9px; margin:0;}
QScrollBar:horizontal {background:transparent;height:9px; margin:0;}
QScrollBar::handle {background:#C9D6D4;border-radius:4px;min-height:25px;min-width:25px;}
QScrollBar::handle:hover {background:#89A8A2;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QScrollBar::add-line,QScrollBar::sub-line {height:0; width:0;}
QTableView {border:0px;background:white;outline:0; gridline-color:#E6EFED; alternate-background-color:#F6F9F8;
 selection-background-color:#E0F3ED;selection-color:#123C34;color:#203936; font-size:13px;}
QTableView::item {padding:0 6px; border:0px;}
QTableView::item:hover {background:#EFF8F6;}
QTableView::item:selected {background:#D9EFE9; color:#103F35;}
QHeaderView {background:transparent;}
QHeaderView::section {background:#EFF5F3; color:#47645E; border:0; padding:0 9px; height:34px;font-weight:600;font-size:13px;}
QProgressBar {border:0; background:#DBEBE6; border-radius:3px; max-height:6px; text-align:center;}
QProgressBar::chunk {background:#008873; border-radius:3px;}
QToolTip {background:#173B36;color:#FFFFFF; border:0;padding:5px;}
QDialog,QMessageBox {background:#F5F8F7;}
QTextBrowser {background:white;border:1px solid #DCE6E4;border-radius:9px; padding:12px;}
"""


def layout(parent=None, *, vertical=False, margin=0, gap=10):
    box = (QVBoxLayout if vertical else QHBoxLayout)(parent)
    box.setSpacing(gap)
    box.setContentsMargins(*((margin,) * 4 if isinstance(margin, int) else margin))
    return box


def label(text="", style="", *, wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(style)
    w.setWordWrap(wrap)
    return w


def button(text, action=None, style="", glyph=None, *, color=None):
    control = QPushButton(text)
    control.setObjectName(style)
    control.setCursor(Qt.PointingHandCursor)
    if glyph:
        color = color or (WHITE if style in ("primary", "run") else GREEN)
        control.setIcon(icon(glyph, color))
        control.setIconSize(QSize(18, 18) if style != "nav" else QSize(21, 21))
    if action:
        control.clicked.connect(action)
    return control


def frame(name="card"):
    w = QFrame()
    w.setObjectName(name)
    return w


def scroll_panel():
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    panel = QWidget()
    panel.setObjectName("page")
    scroll.setWidget(panel)
    return scroll, layout(panel, vertical=True, margin=(26, 22, 26, 22), gap=16)


class Choice(QComboBox):
    """绘制与系统主题无关的下拉指示，避免在滚动设置页时误改单位。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(pen("#456F68", 1.6))
        painter.translate(self.width() - 17, self.height() / 2)
        painter.drawPolyline(points((-4, -2), (0, 2), (4, -2)))
        painter.end()


def field(placeholder="", max_length=150):
    edit = QLineEdit()
    edit.setAcceptDrops(False)
    edit.setPlaceholderText(placeholder)
    edit.setMaxLength(max_length)
    edit.setClearButtonEnabled(True)
    edit.setMinimumWidth(30)
    edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return edit


def labeled(title, control):
    row = layout(vertical=True, gap=5)
    control.setAccessibleName(title)
    row.addWidget(label(title, "field"))
    row.addWidget(control)
    return row


def card_title(title, glyph):
    row = layout(gap=9)
    mark = label()
    mark.setPixmap(icon(glyph).pixmap(21, 21))
    row.addWidget(mark)
    row.addWidget(label(title, "h2"))
    row.addStretch()
    return row
