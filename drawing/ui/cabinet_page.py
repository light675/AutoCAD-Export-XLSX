# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""柜体检查工作台。列表、三维图与工作簿共用同一份装配数据和规则结果。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHeaderView,
    QMessageBox,
    QSizePolicy,
    QSlider,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from desktop_style import Choice, button, frame, label, layout
from drawing.cabinet.checks import Options, check_assembly
from drawing.cabinet.cuts import Case
from drawing.cabinet.exchange import read_model, write_model
from drawing.cabinet.layout import Design, Outline, build
from drawing.cabinet.model import Panel
from drawing.cabinet.report import export_workbook

from .cabinet_forms import CheckDialog, DesignDialog, PanelDialog
from .canvas3d import Canvas
from .tasks import ReaderJob


def _read(path, unit):
    return read_model(Path(path), unit=unit)


class PanelList(QTableWidget):
    """按右栏的实际宽度分配列宽。窄屏也为编号留出空间。"""

    def __init__(self):
        super().__init__()
        self.issues = False
        self.setWordWrap(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setMinimumSize(220, 91)
        self.setStyleSheet(
            "QTableView{font-size:13px;} QTableView::item{padding:0 4px;} QHeaderView::section{padding:0 4px;}"
        )

    def columns(self, issues):
        self.issues = issues
        self.horizontalHeader().setMinimumSectionSize(38)
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.Interactive)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()
        if self.currentIndex().isValid():
            self.scrollTo(self.currentIndex())

    def _fit(self):
        if self.columnCount() != 3:
            return
        width = self.viewport().width()
        if self.issues:
            self.setColumnWidth(0, 40 if width < 280 else 55)
            self.setColumnWidth(1, max(80, min(114, int(width * 0.37))))
        else:
            self.setColumnWidth(0, 53 if width < 280 else 65)
            self.setColumnWidth(1, max(60, min(107, int(width * 0.3))))


class CabinetPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("page")
        self.history = []
        self.options = Options()
        self.design = Design()
        self.outlines = []
        self.cases = []
        self.trial_index = 0
        self.selected = ""
        self.alert = None
        self.project = None
        self.report = None
        self.reader = ReaderJob(self, "读取三维数据并整理板件…")
        self.reader.completed.connect(self.imported)
        self.outer = layout(self, vertical=True, margin=(22, 18, 22, 16), gap=11)
        self.tools()
        self.body = QSplitter(Qt.Horizontal)
        self.body.setChildrenCollapsible(False)
        self.body.setHandleWidth(12)
        self.outer.addWidget(self.body, 1)
        self.setup_view()
        self.setup_index()
        self.body.setSizes([620, 330])
        self.footer = layout(gap=8)
        self.more = button("检查参数", self.configure, "flat", "settings")
        self.footer.addWidget(self.more)
        self.undo = button("撤销", self.restore, "flat", "back")
        self.footer.addWidget(self.undo)
        self.footer.addStretch()
        self.footer.addWidget(button("保存模型", self.save_model, "", "folder"))
        self.footer.addWidget(button("导出检查报告", self.save_excel, "primary", "sheet"))
        self.outer.addLayout(self.footer)
        self.apply(build(self.design, source="内置示例"), remember=False)

    def tools(self):
        bar = layout(gap=7)
        bar.addWidget(label("三维柜体", "heading"))
        self.status = label("", "tag")
        self.status.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.status.setMinimumWidth(0)
        bar.addWidget(self.status)
        bar.addStretch()
        self.use_trial = button("切料试拼", self.open_trial, "flat")
        self.use_trial.hide()
        bar.addWidget(self.use_trial)
        self.use_outline = button("图纸外廓", lambda: self.new_design(True), "flat")
        self.use_outline.hide()
        bar.addWidget(self.use_outline)
        bar.addWidget(button("导入模型", self.load_file, "", "folder"))
        bar.addWidget(button("按尺寸建柜", lambda: self.new_design(False), "primary", "plus"))
        self.outer.addLayout(bar)
        self.note = label("", "note", wrap=True)
        self.outer.addWidget(self.note)

    def setup_view(self):
        card = frame()
        self.body.addWidget(card)
        area = layout(card, vertical=True, margin=12, gap=8)
        tab = layout(gap=5)
        self.group = Choice()
        self.group.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.group.currentIndexChanged.connect(self.switch_group)
        tab.addWidget(self.group, 1)
        self.camera = Choice()
        for title, position in (
            ("轴测", (32, 19)),
            ("正面", (0, 0)),
            ("侧面", (90, 0)),
            ("俯视", (0, 90)),
            ("背面", (180, 0)),
        ):
            self.camera.addItem(title, position)
        self.camera.setMinimumWidth(86)
        tab.addWidget(self.camera)
        self.canvas = Canvas()
        self.canvas.picked.connect(self.pick)
        self.camera.activated.connect(lambda _: self.canvas.projection(self.camera.currentData()))
        tab.addWidget(button("复位", self.reset_view, "flat"))
        area.addLayout(tab)
        area.addWidget(self.canvas, 1)
        row = layout(gap=10)
        self.doors = QCheckBox("门板")
        self.back = QCheckBox("背板")
        self.back.setChecked(True)
        for c in (self.doors, self.back):
            row.addWidget(c)
            c.toggled.connect(self.update_view)
        self.only = QCheckBox("只看选中")
        self.only.toggled.connect(self.update_view)
        row.addStretch()
        row.addWidget(self.only)
        area.addLayout(row)
        sliders = layout(gap=6)
        self.explode = QSlider(Qt.Horizontal)
        self.explode.setRange(0, 80)
        self.swing = QSlider(Qt.Horizontal)
        self.witness = None
        self.swing.setRange(0, 900)
        self.swing.setPageStep(50)
        self.swing.setAccessibleName("开门角度（每格 0.1 度）")
        self.swing.valueChanged.connect(self.swing_changed)
        self.explode.valueChanged.connect(self.update_view)
        self.swing_text = label("开门 0°", "small")
        self.swing_text.setMinimumWidth(72)
        sliders.addWidget(label("分解", "small"))
        sliders.addWidget(self.explode, 1)
        sliders.addWidget(self.swing_text)
        sliders.addWidget(self.swing, 1)
        area.addLayout(sliders)
        self.instructions = label("拖动旋转   ·   右键平移   ·   滚轮缩放   ·   点选板件", "small", wrap=True)
        area.addWidget(self.instructions)

    def setup_index(self):
        card = frame()
        self.body.addWidget(card)
        right = layout(card, vertical=True, margin=12, gap=9)
        nav = layout(gap=5)
        self.tabs = QButtonGroup(self)
        self.problems = button("问题", lambda: self.fill_grid(), "tab")
        self.parts = button("板件", lambda: self.fill_grid(), "tab")
        for b in (self.problems, self.parts):
            b.setCheckable(True)
            self.tabs.addButton(b)
            nav.addWidget(b, 1)
        right.addLayout(nav)
        self.table = PanelList()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.currentCellChanged.connect(self.selected_row)
        self.table.cellDoubleClicked.connect(self.double_click)
        right.addWidget(self.table, 1)
        self.info = label("", "detail", wrap=True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info.setMinimumHeight(60)
        self.info.setMaximumHeight(115)
        right.addWidget(self.info)
        actions = layout(gap=3)
        self.edit = button("编辑", lambda: self.edit_panel(False), "flat")
        self.remove = button("移除", self.remove_panel, "bare")
        actions.addWidget(button("新增", lambda: self.edit_panel(True), "flat", "plus"))
        actions.addWidget(self.edit)
        actions.addStretch()
        actions.addWidget(self.remove)
        right.addLayout(actions)
        self.rule_note = label("", "small", wrap=True)
        right.addWidget(self.rule_note)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.height() < 580 or self.width() < 730
        self.outer.setContentsMargins(*((10, 8, 10, 8) if compact else (22, 18, 22, 16)))
        self.outer.setSpacing(5 if compact else 11)
        if hasattr(self, "instructions"):
            self.instructions.setVisible(not compact)
            self.rule_note.setVisible(not compact)
            self.info.setMinimumHeight(36 if compact else 60)

    def apply(self, assembly, *, remember=True, options=None, focus=None):
        try:
            report = check_assembly(assembly, options or self.options)
        except ValueError as exc:
            QMessageBox.warning(self, "无法核查", str(exc))
            return False
        if remember and self.report is not None:
            self.history = (self.history + [(self.report.assembly, self.options, self.design)])[-20:]
        previous = self.group.currentText()
        self.report = report
        self.options = report.options
        self.undo.setEnabled(bool(self.history))
        self.groups = assembly.groups()
        self.group.blockSignals(True)
        self.group.clear()
        self.group.addItems(list(self.groups))
        if previous in self.groups:
            self.group.setCurrentText(previous)
        self.group.blockSignals(False)
        self.switch_group()
        if focus:
            self.pick(focus)
        return True

    def switch_group(self, *_):
        group = self.group.currentText()
        self.panels = self.groups[group]
        self.findings = [x for x in self.report.findings if x.group == group]
        self.parts.setText(f"板件  {len(self.panels)}")
        self.problems.setText(f"问题  {len(self.findings)}")
        self.problems.setChecked(bool(self.findings))
        self.parts.setChecked(not self.findings)
        self.selected = ""
        self.alert = None
        assembly = self.report.assembly
        status = "参数推演" if assembly.inferred else "导入坐标"
        if assembly.inferred and assembly.origin.startswith("二维切料试拼"):
            status = "切料试拼"
        self.status.setText(f"{status}  ·  {len(self.panels)} 件")
        limitation = "按参数假设板位，请对照原图。" if assembly.inferred else "按编号检查几何关系。"
        if self.findings:
            label_text = f"发现 {len(self.findings)} 条核查事项。"
        else:
            label_text = "当前规则未发现异常。"
        text = f"{assembly.origin}    /    {limitation}{label_text}不含承载力验算。"
        self.note.setText(text)
        self.note.setToolTip("\n".join([text, *self.report.notes]))
        self.rule_note.setText(
            f"公差 {self.options.tolerance:g} mm   ·   接触间隙 {self.options.joint_gap:g} mm"
        )
        self.reset_view()
        self.fill_grid()

    def reset_view(self):
        self.camera.setCurrentIndex(0)
        self.canvas.reset_camera()
        self.only.setChecked(False)
        self.explode.setValue(0)
        self.witness = None
        self.swing.setRange(0, round(self.options.max_opening * 10))
        self.swing.setValue(0)
        self.back.setChecked(True)
        self.doors.setChecked(all(p.kind == "door" for p in self.panels))
        self.swing.setEnabled(any(p.hinge for p in self.panels))
        self.swing.setToolTip("选中开门问题或带铰链的门板时仅旋转该门，其他情况预览全部已设铰链的门板。")
        self.doors.setEnabled(any(p.kind == "door" for p in self.panels))
        self.back.setEnabled(any(p.kind == "back" for p in self.panels))
        self.update_view()

    def swing_changed(self, angle):
        self.witness = None
        if angle:
            self.doors.setChecked(True)
        self.update_view()

    def show_clash(self):
        """与报告保持相同的单扇转动和浮点角度，避免整数滑块跳过窄区间。"""
        code = self.alert.parts[0]
        record = next(
            (item for item in self.report.travel if item.group == self.alert.group and item.door == code),
            None,
        )
        if record is None or record.witness is None:
            return
        self.explode.setValue(0)
        self.swing.setValue(max(1, round(record.witness * 10)))
        self.witness = record.witness

    def update_view(self, *_):
        active = {self.selected} if self.selected else set()
        if self.alert:
            active = set(self.alert.parts)
        marks = {k: self.alert.severity if self.alert else "选中" for k in active}
        if not marks:
            marks = {c: m.severity for m in reversed(self.findings) for c in m.parts}
        panels = (
            [p for p in self.panels if p.code in active] if self.only.isChecked() and active else self.panels
        )
        self.canvas.show_doors = self.doors.isChecked() or all(p.kind == "door" for p in panels)
        self.canvas.show_back = self.back.isChecked() or all(p.kind == "back" for p in panels)
        self.canvas.spread = self.explode.value() / 100
        moving = self.alert.parts[0] if self.alert and self.alert.rule == "开门干涉" else None
        if not moving and any(p.code == self.selected and p.kind == "door" and p.hinge for p in self.panels):
            moving = self.selected
        self.canvas.moving_door = moving
        self.canvas.swing = self.witness if self.witness is not None else self.swing.value() / 10
        angle = f"{self.canvas.swing:.3f}".rstrip("0").rstrip(".")
        self.swing_text.setText(("单扇 " if moving else "开门 ") + angle + "°")
        self.canvas.set_data(panels, marks)
        self.edit.setEnabled(bool(self.selected))
        self.remove.setEnabled(bool(self.selected) and len(self.panels) > 1)

    def fill_grid(self):
        issues = self.problems.isChecked()
        self.selected = ""
        self.alert = None
        self.witness = None
        self.swing.setValue(0)
        if issues:
            headers = ["级别", "核查项目", "关联板件"]
            values = [(x.severity, x.rule, "、".join(x.parts)) for x in self.findings]
        else:
            headers = ["编号", "名称", "局部尺寸 / mm"]
            values = [(x.code, x.name, " × ".join(f"{n:g}" for n in x.size)) for x in self.panels]
        self.table.blockSignals(True)
        self.table.clear()
        self.table.setColumnCount(3)
        self.table.setRowCount(len(values))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.columns(issues)
        for r, row in enumerate(values):
            for c, text in enumerate(row):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if issues and c == 0:
                    item.setForeground(QColor({"高": "#B23F39", "中": "#A86410", "提示": "#286799"}[text]))
                self.table.setItem(r, c, item)
        self.table.setCurrentCell(-1, -1)
        self.table.clearSelection()
        self.table.blockSignals(False)
        self.info.setText(
            "点击问题可高亮相关板件。"
            if issues and values
            else "当前规则未发现异常。请结合实际连接方式复核。"
            if issues
            else "在图中点选，或双击表格行修改板件位置、角度与尺寸。"
        )
        if issues and values:
            self.table.selectRow(0)
        self.table.horizontalScrollBar().setValue(0)
        self.update_view()

    def selected_row(self, row, *_):
        if row < 0:
            return
        self.alert = None
        self.selected = ""
        self.witness = None
        if self.problems.isChecked():
            self.alert = self.findings[row]
            self.info.setText("、".join(self.alert.parts[:3]) + "    " + self.alert.detail)
            chosen = [p for p in self.panels if p.code in self.alert.parts]
            if len(chosen) == 1:
                self.selected = chosen[0].code
            if any(p.kind == "door" for p in chosen):
                self.doors.setChecked(True)
            if self.alert.rule == "开门干涉":
                self.show_clash()
            else:
                self.swing.setValue(0)
        else:
            p = self.panels[row]
            self.selected = p.code
            xyz = " / ".join(f"{v:.2f}" for v in p.center)
            self.info.setText(f"{p.code}  ·  {p.name}\n中心 {xyz} mm")
            if p.kind == "door":
                self.doors.setChecked(True)
            if p.kind == "back":
                self.back.setChecked(True)
        self.info.setToolTip(self.info.text())
        self.update_view()

    def pick(self, code):
        self.parts.setChecked(True)
        self.fill_grid()
        for row, panel in enumerate(self.panels):
            if panel.code == code:
                self.table.selectRow(row)
                return

    def double_click(self, row, column):
        if self.alert:
            self.pick(self.alert.parts[0])
        else:
            self.edit_panel(False)

    def restore(self):
        if self.history:
            assembly, opt, self.design = self.history.pop()
            self.apply(assembly, remember=False, options=opt)

    def configure(self):
        dialog = CheckDialog(self, self.options)
        if dialog.exec() == QDialog.Accepted:
            self.apply(self.report.assembly, options=dialog.output)

    def new_design(self, from_source):
        dialog = DesignDialog(self, self.design, self.outlines if from_source else ())
        if dialog.exec() == QDialog.Accepted:
            source = "自定义推演"
            if from_source:
                source = "外廓推演 · " + self.outlines[dialog.source.currentIndex()].source
            else:
                self.project = None
            if self.apply(build(dialog.output, source=source)):
                self.design = dialog.output

    def load_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "打开三维板件或 CAD 实体",
            "",
            "三维模型与板件 (*.json *.csv *.xlsx *.dxf *.dwg);;坐标表 (*.xlsx *.csv);;CAD (*.dxf *.dwg);;JSON (*.json)",
        )
        if path:
            self.load_path(path)

    def load_path(self, path):
        self.reader.start(_read, path, self.owner.settings.unit.currentData())

    def imported(self, assembly):
        self.project = None
        self.outlines = []
        self.cases = []
        self.use_trial.hide()
        self.use_outline.hide()
        self.loaded(assembly)

    def loaded(self, assembly):
        if self.apply(assembly) and assembly.notes and not assembly.inferred:
            QMessageBox.information(self, "三维读取说明", "\n".join(assembly.notes[:8]))

    def use_result(self, result, project=None):
        self.project = project
        self.outlines = [Outline(**item) for item in result.outlines]
        self.use_outline.setVisible(bool(self.outlines))
        self.cases = [Case.restore(c) for c in result.fit_cases]
        self.trial_index = 0
        self.use_trial.setVisible(bool(self.cases))
        if result.counts.get("spatial"):
            try:
                self.loaded(read_model(Path(result.folder) / "三维检查" / "柜体模型.json"))
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "无法打开三维板件", str(exc))
        elif self.cases:
            self.open_trial()
        elif self.outlines:
            self.new_design(True)

    def open_trial(self):
        from .trial_dialog import TrialDialog

        if not self.cases:
            return
        dialog = TrialDialog(self, self.cases, self.trial_index)
        if dialog.exec() == QDialog.Accepted and dialog.output is not None and dialog.agree.isChecked():
            if self.apply(dialog.output):
                self.trial_index = dialog.source.currentIndex()
        dialog.deleteLater()

    def edit_panel(self, adding):
        group = self.group.currentText()
        if adding:
            ids = {p.code for p in self.panels}
            i = next(n for n in range(1, len(ids) + 2) if f"P{n:03d}" not in ids)
            current = Panel(
                f"P{i:03d}", "新增层板", self.report.assembly.bounds.center, (600, 320, 18), group=group
            )
        else:
            current = next((p for p in self.panels if p.code == self.selected), None)
            if current is None:
                return
        dialog = PanelDialog(self, current, adding)
        if dialog.exec() == QDialog.Accepted:
            updated = dialog.output
            panels = [updated if p is current else p for p in self.report.assembly.panels]
            if adding:
                panels.append(updated)
            self.manual(panels, updated.code)

    def remove_panel(self):
        group = self.group.currentText()
        keep = [p for p in self.report.assembly.panels if (p.group, p.code) != (group, self.selected)]
        if len(self.panels) > 1 and self.selected:
            self.manual(keep)

    def manual(self, panels, focus=None):
        existing = self.report.assembly
        prefix = existing.origin.split(" · 手动调整")[0]
        self.apply(replace(existing, panels=panels, origin=prefix + " · 手动调整"), focus=focus)

    def save_model(self):
        path, kind = QFileDialog.getSaveFileName(
            self,
            "保存三维模型副本",
            str(self.owner.output / "柜体模型"),
            "三维模型 (*.json);;板件坐标 (*.csv)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if path:
            target = Path(path).with_suffix(".csv" if "*.csv" in kind else ".json")
            self.write(lambda: write_model(self.report.assembly, target))

    def save_excel(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "保存柜体核查报告",
            str(self.owner.output / "柜体三维检查.xlsx"),
            "Excel 工作簿 (*.xlsx)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if path:
            self.write(lambda: export_workbook(self.report, Path(path).with_suffix(".xlsx"), self.project))

    def write(self, writer):
        try:
            result = writer()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        QMessageBox.information(self, "保存完成", f"已保留原文件。新文件位于\n{result}")
