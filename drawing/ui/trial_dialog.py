# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""选择切料表中的柜箱，比较接法与前后退位假设，再将模型交给三维检查页。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QPlainTextEdit, QSizePolicy, QSplitter, QWidget

from desktop_style import Choice, button, frame, label, labeled, layout
from drawing.cabinet.checks import check_assembly
from drawing.cabinet.tryfit import JOINTS, fit, recommend, row_list

from .canvas3d import Canvas


class TrialDialog(QDialog):
    def __init__(self, owner, cases, index=0):
        super().__init__(owner)
        self.cases = cases
        self.options = owner.options
        self.setWindowTitle("切料试拼  ·  确认柜体接法")
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint)
        screen = self.screen().availableGeometry()
        self.resize(min(940, screen.width() - 60), min(660, screen.height() - 80))
        outer = layout(self, vertical=True, margin=15, gap=9)
        bar = layout()
        bar.addWidget(label("切料试拼", "heading"))
        self.source = Choice()
        self.source.setMinimumWidth(140)
        self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        for n, c in enumerate(cases, 1):
            self.source.addItem(
                f"{n} / {len(cases)}    {c.label}    ·    报价行 {row_list(cut.row for cut in c.core)}"
            )
        self.source.setCurrentIndex(index)
        bar.addWidget(self.source, 1)
        self.previous = button("上一组", lambda: self.step(-1), "flat")
        self.forward = button("下一组", lambda: self.step(1), "flat")
        bar.addWidget(self.previous)
        bar.addWidget(self.forward)
        outer.addLayout(bar)
        body = QSplitter(Qt.Horizontal)
        body.setChildrenCollapsible(False)
        left = frame()
        preview = layout(left, vertical=True, margin=8, gap=4)
        self.canvas = Canvas()
        self.canvas.picked.connect(self.selected)
        preview.addWidget(self.canvas, 1)
        self.detail = label("", "small", wrap=True)
        preview.addWidget(self.detail)
        body.addWidget(left)
        right = QWidget()
        form = layout(right, vertical=True, margin=(6, 3, 1, 1))
        method = layout(gap=8)
        self.joint = Choice()
        for key, title in JOINTS.items():
            self.joint.addItem(title, key)
        self.joint.currentIndexChanged.connect(self.update_trial)
        self.align = Choice()
        self.align.addItems(["后沿对齐", "前沿对齐"])
        self.align.currentIndexChanged.connect(self.update_trial)
        method.addLayout(labeled("框架接法", self.joint), 3)
        method.addLayout(labeled("深度基准", self.align), 2)
        form.addLayout(method)
        self.size_text = label("", "lead", wrap=True)
        form.addWidget(self.size_text)
        self.message = label("", "tag", wrap=True)
        form.addWidget(self.message)
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        form.addWidget(self.info, 1)
        body.addWidget(right)
        body.setSizes([470, 410])
        outer.addWidget(body, 1)
        self.agree = QCheckBox("已核对归组和接法，按当前假设试拼")
        self.agree.toggled.connect(self.can_use)
        bottom = layout(gap=8)
        bottom.addWidget(self.agree)
        bottom.addStretch()
        bottom.addWidget(button("取消", self.reject))
        self.use = button("进入三维核查", self.accept, "primary", "cube")
        bottom.addWidget(self.use)
        outer.addLayout(bottom)
        self.source.currentIndexChanged.connect(self.choose)
        self.choose()

    def step(self, offset):
        self.source.setCurrentIndex(self.source.currentIndex() + offset)

    def choose(self, *_):
        i = self.source.currentIndex()
        self.previous.setEnabled(i > 0)
        self.forward.setEnabled(i + 1 < len(self.cases))
        self.source.setToolTip(self.source.currentText())
        self.joint.blockSignals(True)
        self.joint.setCurrentIndex(self.joint.findData(recommend(self.cases[i])))
        self.joint.blockSignals(False)
        self.canvas.reset_camera()
        self.update_trial()

    def can_use(self, *_):
        self.use.setEnabled(self.output is not None and self.agree.isChecked())

    def update_trial(self, *_):
        self.output = None
        self.agree.setChecked(False)
        self.can_use()
        c = self.cases[self.source.currentIndex()]
        try:
            trial = fit(c, self.joint.currentData(), rear=self.align.currentIndex() == 0)
            report = check_assembly(trial.assembly, self.options)
        except ValueError as exc:
            self.canvas.hide()
            self.message.setText(str(exc))
            self.size_text.clear()
            self.info.clear()
            self.detail.clear()
            return
        self.output = trial.assembly
        self.marks = {k: m.severity for m in reversed(report.findings) for k in m.parts}
        self.size_text.setText("宽 × 深 × 高    " + " × ".join(f"{x:g}" for x in trial.dimensions) + " mm")
        self.message.setText(
            f"试拼 {len(self.output.panels)} 件    ·    未拼 {len(trial.omitted)} 行    ·    几何提示 {len(report.findings)} 条"
        )
        matters = list(trial.warnings) or ["请核对板件方向、退位与层板安装位置。"]
        note = "\n".join(matters)
        cuts = "\n".join(f"{p.key}    {p.name}    {p.span:g} × {p.depth:g} × {p.thickness:g}" for p in c.core)
        lines = [
            note,
            "框架报价行与尺寸（mm）\n" + cuts,
            *self.output.notes,
            "此处只检查已试拼板件的几何关系，不自动计价，不能用于承载力或安装安全验算。",
        ]
        self.info.setPlainText("\n\n".join(lines))
        self.canvas.show()
        self.selected("")

    def selected(self, code):
        if not self.output:
            return
        panel = next((p for p in self.output.panels if p.code == code), None)
        marks = self.marks.copy()
        if panel:
            marks[code] = "选中"
            self.detail.setText(
                f"{code}   {panel.name[:48]}    ·    " + " × ".join(f"{x:g}" for x in panel.size) + " mm"
            )
        else:
            self.detail.setText("拖动旋转，滚轮缩放。点击板件查看报价行和空间尺寸。")
        self.canvas.set_data(self.output.panels, marks)
