# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""柜体推演、单块板件与检查参数输入。坐标和推演假设在确认前可修改。"""

from __future__ import annotations

import math
from dataclasses import replace
from itertools import permutations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QMessageBox, QScrollArea, QWidget

from desktop_style import Choice, button, field, label, labeled, layout
from drawing.cabinet.checks import Options
from drawing.cabinet.layout import Design
from drawing.cabinet.model import ROLES, Panel


def numeric(value):
    edit = field("", 24)
    edit.setText(f"{value:.9f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value))
    return edit


def value(edit, integer=False):
    try:
        raw = edit.text().strip()
        n = int(raw) if integer else float(raw)
        if math.isfinite(n):
            return n
    except (OverflowError, ValueError):
        pass
    edit.setFocus()
    raise ValueError("请填写有效" + ("整数" if integer else "数字") + "。")


class Editor(QDialog):
    def __init__(self, owner, title, confirm):
        super().__init__(owner)
        self.setWindowTitle(title)
        self.resize(590, min(660, self.screen().availableGeometry().height() - 72))
        self.output = None
        outer = layout(self, vertical=True, margin=18, gap=12)
        outer.addWidget(label(title, "heading"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        pane = QWidget()
        self.form = layout(pane, vertical=True, margin=(0, 0, 8, 0), gap=12)
        scroll.setWidget(pane)
        outer.addWidget(scroll, 1)
        footer = layout()
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        footer.addWidget(button(confirm, self.confirm, "primary", "ok"))
        outer.addLayout(footer)

    def line(self, *widgets):
        row = layout(gap=14)
        for title, widget in widgets:
            row.addLayout(labeled(title, widget), 1)
        self.form.addLayout(row)

    def confirm(self):
        try:
            self.output = self.collect()
        except ValueError as exc:
            QMessageBox.warning(self, "请检查参数", str(exc))
            return
        self.accept()


class DesignDialog(Editor):
    def __init__(self, parent, design: Design, outlines=()):
        super().__init__(parent, "按外廓推演柜体", "生成并检查")
        self.design = design
        self.outlines = list(outlines)
        if outlines:
            self.source = Choice()
            for item in outlines:
                text = f"{item.code}  {item.name}    " + " × ".join(f"{v:g}" for v in item.raw_dims)
                self.source.addItem(text)
            self.order = Choice()
            mapping = {"W": "宽", "D": "深", "H": "高"}
            for order in permutations("WDH"):
                self.order.addItem(" × ".join(mapping[c] for c in order), "".join(order))
            self.line(("图纸或表格中的外廓候选", self.source), ("原始三项尺寸顺序", self.order))
            self.form.addWidget(
                label("顺序为推测值。请先对照原始图纸确认宽、深、高，再生成模型。", "warning", wrap=True)
            )
        self.group = field("柜号", 120)
        self.group.setText(design.group)
        self.form.addLayout(labeled("柜号", self.group))
        self.fields = {}
        for line in [
            [("width", "柜宽 X / mm"), ("depth", "柜深 Y / mm"), ("height", "柜高 Z / mm")],
            [("thickness", "板厚 / mm"), ("back", "背板厚 / mm"), ("gap", "门缝 / mm")],
            [("dividers", "竖隔板数"), ("shelves", "每格层板数"), ("doors", "门板数")],
        ]:
            for key, _ in line:
                self.fields[key] = numeric(getattr(design, key))
            self.line(*[(title, self.fields[key]) for key, title in line])
        self.form.addWidget(
            label(
                "外廓含门和背板。按侧板包顶底、等距分格、外贴背板和全盖门推演。背板厚度或门板数填 0 即可去掉对应部件。",
                "note",
                wrap=True,
            )
        )
        self.form.addStretch()
        if outlines:
            self.source.currentIndexChanged.connect(self.select)
            self.order.currentIndexChanged.connect(self.fill_dims)
            self.select()

    def select(self):
        outline = self.outlines[self.source.currentIndex()]
        self.group.setText(outline.code or outline.source)
        self.order.setCurrentIndex(self.order.findData(outline.order))
        self.fill_dims()

    def fill_dims(self):
        outline = self.outlines[self.source.currentIndex()]
        for key, n in zip(("width", "depth", "height"), outline.dimensions(self.order.currentData())):
            self.fields[key].setText(f"{n:g}")

    def collect(self):
        args = {
            k: value(control, k in ("dividers", "shelves", "doors")) for k, control in self.fields.items()
        }
        result = Design(**args, group=self.group.text().strip() or "柜体 01")
        result.validate()
        return result


class CheckDialog(Editor):
    def __init__(self, parent, current: Options):
        super().__init__(parent, "三维检查参数", "重新检查")
        self.controls = {}
        for line in [
            [("tolerance", "允许穿入 / mm"), ("joint_gap", "最大接触间隙 / mm")],
            [("max_span", "层板参考净跨 / mm"), ("door_gap", "门缝参考下限 / mm")],
            [("min_contact", "最小接触面积 / mm²"), ("max_opening", "开门终点 / 1° 至 180°")],
        ]:
            for key, _ in line:
                self.controls[key] = numeric(getattr(current, key))
            self.line(*[(title, self.controls[key]) for key, title in line])
        self.swing = QCheckBox("对已指定铰链的门扇逐扇检查开门干涉")
        self.swing.setChecked(current.swing)
        self.form.addWidget(self.swing)
        self.form.addWidget(
            label(
                "层板参考净跨为 0 时关闭跨度提醒。阈值由使用者按项目调整，不能据此判断承载力。门以正面外缘为铰轴，其他部件静止。竖直板件检查连续角度区间，倾斜障碍物另做三维复核。",
                "note",
                wrap=True,
            )
        )
        self.form.addStretch()
        self.resize(550, min(485, self.screen().availableGeometry().height() - 72))

    def collect(self):
        return Options(
            **{k: value(control) for k, control in self.controls.items()}, swing=self.swing.isChecked()
        )


class PanelDialog(Editor):
    def __init__(self, parent, panel: Panel, adding=False):
        super().__init__(parent, "新增板件" if adding else "编辑板件", "应用并检查")
        self.panel = panel
        self.code = field("同一柜体内唯一", 120)
        self.code.setText(panel.code)
        self.name = field("部件名称", 150)
        self.name.setText(panel.name)
        self.line(("板件编号", self.code), ("名称", self.name))
        self.role = Choice()
        for key, title in ROLES.items():
            self.role.addItem(title, key)
        self.role.setCurrentIndex(self.role.findData(panel.role))
        self.hinge = Choice()
        for key, title in [("", "未指定"), ("left", "左铰链"), ("right", "右铰链")]:
            self.hinge.addItem(title, key)
        self.hinge.setCurrentIndex(self.hinge.findData(panel.hinge))
        self.line(("构件类别", self.role), ("柜门铰链位置", self.hinge))
        self.coords = {}
        for k, title, unit in (
            ("center", "中心", "mm"),
            ("size", "局部尺寸", "mm"),
            ("rotation", "旋转", "°"),
        ):
            self.coords[k] = [numeric(n) for n in getattr(panel, k)]
            self.line(*[(f"{title} {axis} / {unit}", edit) for axis, edit in zip("XYZ", self.coords[k])])
        self.anchor = QCheckBox("此件已独立固定，例如壁挂支承")
        self.anchor.setChecked(panel.anchor)
        self.form.addWidget(self.anchor)
        self.form.addWidget(
            label(
                "X 沿柜宽，Y 从前向后，Z 向上。围绕中心按 X、Y、Z 的顺序转动。门扇局部 X 为宽、Y 为厚，Z 竖直。",
                "note",
                wrap=True,
            )
        )
        if panel.source:
            info = label("原始来源   " + panel.source, "small", wrap=True)
            info.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.form.addWidget(info)
        self.form.addStretch()

    def collect(self):
        coords = {k: tuple(value(t) for t in widgets) for k, widgets in self.coords.items()}
        result = replace(
            self.panel,
            code=self.code.text(),
            name=self.name.text(),
            role=self.role.currentData(),
            hinge=self.hinge.currentData(),
            anchor=self.anchor.isChecked(),
            **coords,
        )
        if result.hinge and result.kind != "door":
            raise ValueError("只有门板可以指定铰链。")
        return result
