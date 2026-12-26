# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""双路实测柜体的同步视图，两侧使用同一坐标、比例和镜头。"""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QStackedWidget

from desktop_style import Choice, button, frame, label, layout
from drawing.cabinet.model import ROLES
from drawing.millwork.paired_solids import Instance, panel
from drawing.millwork.plan import fmt

from .canvas3d import Canvas


def _values(nums):
    return "  /  ".join(map(fmt, nums))


def _detail(p):
    if not p:
        return "当前板件无对应实体"
    hinge = {"left": "左铰链", "right": "右铰链", "-": ""}[p.hinge]
    return (
        f"{p.cabinet}   {p.code}   {ROLES[p.role]}   #{p.handle}   {hinge}\n"
        f"中心    {_values(p.center)}\n三轴    {_values(p.size)}"
    )


def _difference(row: Instance):
    if not row.differences:
        return "两份表内的对应实体在核验公差内相符"
    result = [name for name in row.differences if name not in ("位置", "尺寸")]
    if row.left and row.right:
        for key, name in (("center", "位置"), ("size", "尺寸")):
            if name in row.differences:
                a, b = getattr(row.left, key), getattr(row.right, key)
                deltas = [(axis, round(y - x, 6)) for axis, x, y in zip("XYZ", a, b, strict=True)]
                result.append(
                    name
                    + "变化    "
                    + "    ".join(f"{axis} {value:+g} mm" for axis, value in deltas if value)
                )
    return "     ·     ".join(result)


class SolidDialog(QDialog):
    def __init__(self, owner, items, code="", handle="", side=""):
        super().__init__(owner)
        self.setWindowTitle("柜体实体对照 · 交叉核验记录")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        screen = self.screen().availableGeometry()
        self.resize(min(1120, screen.width() - 45), min(780, screen.height() - 55))
        self.items = items
        self.filtered = []
        self.selection = None
        self.cameras = {}
        self.groups = {}
        self.detail = {}
        self.panels = {}
        self.empty = {}
        self.owner_code = None

        box = layout(self, vertical=True, margin=15, gap=9)
        line = layout(gap=6)
        line.addWidget(label("实体对照", "h2"))
        self.pick = Choice()
        self.pick.setSizeAdjustPolicy(Choice.AdjustToMinimumContentsLengthWithIcon)
        self.pick.setMinimumContentsLength(12)
        self.pick.setAccessibleName("板号与实体句柄")
        line.addWidget(self.pick, 1)
        self.only = QCheckBox("仅差异")
        count = sum(bool(row.differences) for row in items)
        self.only.setText(f"仅差异 {count}")
        self.only.setEnabled(bool(count))
        line.addWidget(self.only)
        self.doors = QCheckBox("门板")
        line.addWidget(self.doors)
        self.single = QCheckBox("仅选中")
        line.addWidget(self.single)
        line.addWidget(button("复位", self.home, "flat"))
        box.addLayout(line)
        self.info = label("", "detail", wrap=True)
        box.addWidget(self.info)

        scene = layout(gap=12)
        for k, name in (("left", "DXF 实体"), ("right", "DWG 实体")):
            pad = frame()
            col = layout(pad, vertical=True, margin=10, gap=6)
            title = layout()
            title.addWidget(label(name, "lead"))
            title.addStretch()
            self.groups[k] = label("", "small")
            title.addWidget(self.groups[k])
            col.addLayout(title)
            self.panels[k] = group = QStackedWidget()
            self.cameras[k] = canvas = Canvas()
            canvas.setMinimumSize(155, 110)
            canvas.setAccessibleName(name + "。拖动旋转，右键平移，滚轮缩放。")
            canvas.picked.connect(partial(self.choose, k))
            group.addWidget(canvas)
            self.empty[k] = label("本侧无对应实体", "detail")
            self.empty[k].setAlignment(Qt.AlignCenter)
            group.addWidget(self.empty[k])
            col.addWidget(group, 1)
            self.detail[k] = label("", "detail", wrap=True)
            col.addWidget(self.detail[k])
            scene.addWidget(pad, 1)
        box.addLayout(scene, 1)
        self.cameras["left"].cameraChanged.connect(self.cameras["right"].follow)
        self.cameras["right"].cameraChanged.connect(self.cameras["left"].follow)
        footer = layout()
        footer.addWidget(
            label(
                "核验时的装配坐标，单位 mm。数值变化按 DWG 减 DXF。拖动旋转，点板件可切换。",
                "small",
                wrap=True,
            ),
            1,
        )
        footer.addWidget(button("关闭", self.accept, "primary"))
        box.addLayout(footer)
        self.only.toggled.connect(self.reload)
        self.pick.currentIndexChanged.connect(self.update_item)
        self.doors.toggled.connect(self.draw)
        self.single.toggled.connect(self.draw)
        self.selection = next(
            (
                p
                for p in items
                if p.code == code
                and (not handle or not side or (getattr(p, side) and getattr(p, side).handle == handle))
            ),
            next((p for p in items if p.code == code), None),
        )
        self.reload()

    def home(self):
        self.cameras["left"].reset_camera()

    def reload(self):
        self.filtered = [row for row in self.items if not self.only.isChecked() or row.differences]
        self.pick.blockSignals(True)
        self.pick.clear()
        for row in self.filtered:
            p = row.left or row.right
            left_label = "#" + row.left.handle if row.left else "缺"
            right_label = "#" + row.right.handle if row.right else "缺"
            label_ = f"{p.cabinet}   {row.code}   {ROLES[p.role]}   {left_label} → {right_label}"
            self.pick.addItem(label_ + "   " + "、".join(row.differences))
        self.pick.setCurrentIndex(
            self.filtered.index(self.selection) if self.selection in self.filtered else 0
        )
        self.pick.blockSignals(False)
        self.update_item()

    def update_item(self, *_):
        i = self.pick.currentIndex()
        if not 0 <= i < len(self.filtered):
            return
        row = self.selection = self.filtered[i]
        self.info.setText(_difference(row))
        if row.owner != self.owner_code:
            self.home()
            self.owner_code = row.owner
        # 内部板件默认摊开查看，避免门板遮挡。门扇本身始终先显示。
        self.doors.blockSignals(True)
        self.doors.setChecked(any(p and p.role == "door" for p in (row.left, row.right)))
        self.doors.blockSignals(False)
        self.draw()

    def choose(self, side, handle):
        if not handle:
            return
        for n, p in enumerate(self.filtered):
            item = getattr(p, side)
            if item and item.handle == handle:
                self.pick.setCurrentIndex(n)
                self.info.setText(_difference(p))
                return
        if self.only.isChecked():
            self.info.setText(_difference(self.selection) + "    ·    取消「仅差异」后可切换到相符板件。")

    def draw(self, *_):
        selected = self.selection
        if not selected:
            return
        scenes = {}
        focus = {}
        for k in self.cameras:
            current = focus[k] = getattr(selected, k)
            cabinet = (current or selected.left or selected.right).cabinet
            pieces = [p for row in self.items if (p := getattr(row, k)) and p.cabinet == cabinet]
            self.groups[k].setText(f"{cabinet}    {len(pieces)} 件")
            self.detail[k].setText(_detail(current))
            if self.single.isChecked():
                pieces = [current] if current else []
            scenes[k] = [panel(p) for p in pieces]
        extent = scenes["left"] + scenes["right"]
        for k, canvas in self.cameras.items():
            current = focus[k]
            panels = scenes[k]
            self.panels[k].setCurrentIndex(0 if panels else 1)
            if not panels:
                continue
            canvas.fit_panels = extent
            canvas.show_doors = self.doors.isChecked() or all(p.kind == "door" for p in panels)
            color = "高" if selected.differences else "选中"
            canvas.set_data(panels, {current.handle: color} if current else {})
