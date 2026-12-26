# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""确认前可检查试画的装配和每一件用料，弹窗本身没有确认出图的入口。"""

from __future__ import annotations

from collections import Counter

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QDialog, QListWidget, QListWidgetItem, QSlider

from desktop_style import button, frame, label, layout
from drawing.millwork.plan import fmt
from drawing.millwork.sample_preview import SampleView

from .canvas3d import Canvas


class SampleDialog(QDialog):
    def __init__(self, parent, view: SampleView):
        super().__init__(parent)
        self.data = view
        self.setWindowTitle("局部试画  ·  核对板件")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        screen = self.screen().availableGeometry()
        self.resize(min(1050, screen.width() - 55), min(718, screen.height() - 75))
        self.setStyleSheet("""
        QDialog{background:#F1F5F4}
        QListWidget{border:0;background:#FFFFFF}
        QListWidget::item{padding:6px 8px;color:#244B44;border-radius:4px;margin:1px 0}
        QListWidget::item:selected{background:#D9F0E9;color:#0A5B4D;font-weight:600}
        QSlider::groove:horizontal{height:5px;background:#D9E5E1;border-radius:2px}
        QSlider::sub-page:horizontal{background:#2D8776;border-radius:2px}
        QSlider::handle:horizontal{background:#13715F;width:14px;margin:-5px 0;border-radius:7px}
        """)
        self.panels = [b.panel for b in view.boards]
        unit = view.unit
        self.door = next((i for i, p in enumerate(self.panels) if p.hinge), None)
        self.stock = view.scope.over_stock()
        body = layout(self, vertical=True, margin=16, gap=9)
        strip = layout(gap=10)
        strip.addWidget(label("试画  /  " + unit.title, "heading"))
        strip.addWidget(label("  ".join((unit.wall, unit.summary)), "detail", wrap=True), 1)
        strip.addWidget(button("复位", self.home, "flat"))
        body.addLayout(strip)
        main = layout(gap=10)
        left = frame()
        scene = layout(left, vertical=True, margin=10, gap=8)
        self.canvas = Canvas()
        self.canvas.setAccessibleName("局部试画，点板件查看用料，拖动旋转，滚轮缩放")
        self.canvas.picked.connect(self.choose)
        scene.addWidget(self.canvas, 1)
        tools = layout(gap=10)
        self.show_doors = QCheckBox("显示门板")
        self.show_doors.setChecked(True)
        self.show_doors.setVisible(self.door is not None)
        self.show_doors.toggled.connect(self.draw)
        tools.addWidget(self.show_doors)
        self.angle_text = label("开门 0°", "small")
        self.angle_text.setMinimumWidth(63)
        self.angle = QSlider(Qt.Horizontal)
        self.angle.setRange(0, 90)
        self.angle.setAccessibleName("开门角度")
        self.angle.valueChanged.connect(self.draw)
        for w in (self.angle_text, self.angle):
            w.setVisible(self.door is not None)
            tools.addWidget(w, int(w is self.angle))
        self.spread_text = label("分解 0%", "small")
        self.spread_text.setMinimumWidth(69)
        tools.addWidget(self.spread_text)
        self.spread = QSlider(Qt.Horizontal)
        self.spread.setRange(0, 100)
        self.spread.setAccessibleName("分解程度")
        self.spread.valueChanged.connect(self.draw)
        tools.addWidget(self.spread, 1)
        scene.addLayout(tools)
        scene.addWidget(label("点板件查看用料，拖动旋转，右键平移，滚轮缩放。", "small", wrap=True))
        main.addWidget(left, 1)

        right = frame()
        right.setMinimumWidth(222)
        right.setMaximumWidth(282)
        col = layout(right, vertical=True, margin=12, gap=8)
        col.addWidget(label(f"试画明细    {len(view.scope.pieces)} 种  /  {len(self.panels)} 件", "lead"))
        self.list = QListWidget()
        self.list.setAccessibleName("试画板件与铰链")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setMinimumHeight(65)
        seen = Counter()
        self.ordinal = []
        for board in view.boards:
            p = board.panel
            hinge = {"left": "左铰", "right": "右铰"}.get(p.hinge, "")
            code = board.piece.code
            seen[code] += 1
            self.ordinal.append(seen[code])
            serial = f" · {seen[code]}" if board.piece.measure.quantity > 1 else ""
            mark = " 超原板" if code in self.stock else ""
            title = f"{code}    {board.piece.measure.name}{serial}  {hinge}{mark}".rstrip()
            row = QListWidgetItem(title)
            if mark:
                row.setForeground(QColor("#965711"))
            row.setToolTip(board.piece.formula)
            self.list.addItem(row)
        self.list.currentRowChanged.connect(self.changed)
        col.addWidget(self.list, 1)
        self.title = label("", "lead", wrap=True)
        self.detail = label("", "detail", wrap=True)
        self.warning = label("", "note", wrap=True)
        self.warning.setStyleSheet("color:#905318;background:#FFF2DA;padding:7px;border-radius:5px;")
        for w in (self.title, self.detail, self.warning):
            col.addWidget(w)
        main.addWidget(right)
        body.addLayout(main, 1)
        footer = layout(gap=10)
        source = (
            "已回读 DXF 柜体实体。选中一扇门可单独试开，其他行控制全部门板。"
            if view.measured and self.door is not None
            else "已回读局部 DXF 柜板。只展示本次试画范围。"
            if view.measured
            else "按试画需求和已回读的清单模拟装配，位置与开口请对照平面详图复尺。"
        )
        footer.addWidget(label(source, "small", wrap=True), 1)
        footer.addWidget(button("返回校样", self.accept, "primary"))
        body.addLayout(footer)
        self.list.setCurrentRow(self.door if self.door is not None else 0)

    def choose(self, handle):
        for i, p in enumerate(self.panels):
            if p.code == handle:
                self.list.setCurrentRow(i)
                return

    def changed(self, index):
        if not 0 <= index < len(self.panels):
            return
        board = self.data.boards[index]
        item = board.piece
        p = board.panel
        if p.hinge:
            self.show_doors.setChecked(True)
        self.title.setText(f"{item.code}    {item.measure.name}")
        dims = " × ".join(map(fmt, item.measure.size))
        handle = f"    DXF #{p.code}" if self.data.measured else "    需求推演"
        n = self.ordinal[index]
        box = board.position.box
        self.detail.setText(
            f"长 × 宽 × 厚  /  mm\n{dims}\n{item.material}    {item.grain}\n同号第 {n} / {item.measure.quantity} 件{handle}\n墙面左下角起    X {fmt(box.x)}    Z {fmt(box.z)}"
        )
        a = self.data.scope.project
        self.warning.setText(
            f"超原板 {fmt(a['stock_length'])} × {fmt(a['stock_width'])} mm。请复核纹向、拼接或改料。"
        )
        self.warning.setVisible(item.code in self.stock)
        self.draw()

    def draw(self, *_):
        index = self.list.currentRow()
        if not 0 <= index < len(self.panels):
            return
        p = self.panels[index]
        self.canvas.show_doors = self.show_doors.isChecked()
        self.canvas.moving_door = p.code if p.hinge else None
        self.canvas.swing = self.angle.value()
        self.canvas.spread = self.spread.value() / 100
        self.angle.setEnabled(self.canvas.show_doors)
        mode = "单扇" if p.hinge else "开门"
        self.angle_text.setText(f"{mode} {self.angle.value()}°")
        self.spread_text.setText(f"分解 {self.spread.value()}%")
        self.canvas.set_data(self.panels, {p.code: "选中"})

    def home(self):
        self.show_doors.setChecked(True)
        self.angle.setValue(0)
        self.spread.setValue(0)
        self.canvas.reset_camera()
