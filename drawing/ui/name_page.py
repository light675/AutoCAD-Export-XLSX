# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""既有表格智能补名。选择原表和参考源，审阅本地或 AI 结果，只另存勾选的名称。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHeaderView,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QTableView,
    QWidget,
)

from desktop_style import Choice, button, field, frame, label, layout
from drawing.naming.provider import Config, request_prepared
from drawing.naming.report import write_review
from drawing.naming.save import write_names
from drawing.naming.suggest import plan_names

from .name_dialog import ProviderDialog
from .name_editor import NameEditor
from .name_model import FILTERS, NameModel
from .save_job import SaveJob
from .tasks import ReaderJob


class NamePage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("page")
        self.config = Config.environment()
        self.job = ReaderJob(self, "本地分析表头、板件文字和已知名称…")
        self.job.completed.connect(self.loaded)
        self.remote = ReaderJob(self, "等待 AI 返回候选名称…")
        self.remote.completed.connect(self.ai_complete)
        self.model = NameModel(self)
        self.outer = layout(self, vertical=True, margin=(22, 18, 22, 16), gap=11)
        header = layout()
        header.addWidget(label("智能补名", "heading"))
        self.local_folder = None
        self.local_mode = None
        self.method = label("本地分析", "tag")
        header.addWidget(self.method)
        header.addStretch()
        self.recent = button("用上次导出作参考", self.last_output, "flat", "sheet")
        header.addWidget(self.recent)
        self.outer.addLayout(header)
        self.subtitle = label(
            "导入缺名称的 CSV 或 XLSX，可选一份已命名的表格或 DWG、DXF 作参考。已有名称、公式与合并区域会保留。",
            "note",
            wrap=True,
        )
        self.outer.addWidget(self.subtitle)
        self.files()
        self.controls()
        self.model.counts_changed.connect(self.counts)
        self.model.warning.connect(lambda message: QMessageBox.warning(self, "请核对名称", message))
        self.counts()

    def files(self):
        controls = frame()
        self.outer.addWidget(controls)
        self.inputs = layout(controls, vertical=True, margin=(16, 12, 16, 12), gap=8)
        self.source = field("选择原表，或拖入 CSV / XLSX", 1024)
        self.reference = field("可选 · 已命名的 DWG、DXF、CSV 或 XLSX", 1024)
        for name, edit, is_ref in (("待补表格", self.source, False), ("参考文件", self.reference, True)):
            row = layout(gap=8)
            row.addWidget(label(name, "field"))
            row.addWidget(edit, 1)
            edit.setAccessibleName(name)
            edit.setReadOnly(True)
            edit.setClearButtonEnabled(False)
            edit.setFocusPolicy(Qt.ClickFocus)
            edit.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            edit.setMinimumWidth(100)
            choose = button("选择", lambda checked=False, ref=is_ref: self.browse(ref), "flat", "folder")
            row.addWidget(choose)
            if is_ref:
                row.addWidget(button("移除", lambda: self.assign(None, True), "bare"))
            else:
                self.inspect = button("分析表格", self.analyze, "primary", "search")
                self.inspect.setEnabled(False)
                row.addWidget(self.inspect)
            self.inputs.addLayout(row)

    def controls(self):
        card = frame()
        self.outer.addWidget(card, 1)
        self.box = layout(card, vertical=True, margin=(14, 12, 14, 12), gap=8)
        bar = layout(gap=6)
        self.filter = Choice()
        self.filter.addItems(FILTERS)
        self.filter.setAccessibleName("按建议和采纳状态筛选")
        self.filter.currentIndexChanged.connect(self.filter_list)
        bar.addWidget(self.filter)
        self.search = field("搜索行号、名称、原文…")
        self.search.setMinimumWidth(72)
        self.search.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_list)
        bar.addWidget(self.search, 1)
        self.confirm = button("勾选强证据", self.model.approve_reliable, "flat", "ok")
        self.confirm.setToolTip("仅勾选当前筛选中可直接追溯的名称。模型和尺寸推测不在其中。")
        self.clear = button("清空勾选", self.model.uncheck, "bare")
        bar.addWidget(self.confirm)
        bar.addWidget(self.clear)
        self.box.addLayout(bar)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(2, NameEditor(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setMinimumHeight(95)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for i, w in enumerate([60, 80, 178, 109, 70, 108, 183, 64, 161, 368]):
            self.table.setColumnWidth(i, w)
        self.table.selectionModel().currentRowChanged.connect(self.details)
        self.table.selectionModel().selectionChanged.connect(self.selection)
        self.table.doubleClicked.connect(self.double_click)
        self.empty = QWidget()
        blank = layout(self.empty, vertical=True, gap=9)
        blank.addStretch()
        self.blank_title = label("从现有表格开始", "h2")
        self.blank_title.setAlignment(Qt.AlignCenter)
        self.blank_msg = label(
            "可以直接分析没有名称列的加工明细。保存时将自动在表尾新增名称列。", "note", wrap=True
        )
        self.blank_msg.setAlignment(Qt.AlignCenter)
        blank.addWidget(self.blank_title)
        blank.addWidget(self.blank_msg)
        blank.addWidget(button("选择待补表格", lambda: self.browse(False), "flat", "plus"), 0, Qt.AlignCenter)
        blank.addStretch()
        self.box.addWidget(self.empty, 1)
        self.box.addWidget(self.table, 1)
        self.explain = QPlainTextEdit()
        self.explain.setReadOnly(True)
        self.explain.setAccessibleName("建议的原始依据")
        self.explain.setFixedHeight(94)
        self.box.addWidget(self.explain)
        bottom = layout(gap=9)
        self.metrics = label("", "note", wrap=True)
        bottom.addWidget(self.metrics, 1)
        self.report = button("复核清单", self.export_review, "flat", "sheet")
        self.report.setToolTip("另存全部缺名行、候选、依据和本次勾选状态为独立的 Excel 表。")
        bottom.addWidget(self.report)
        self.ai = button("AI 辅助", self.ask_ai, "", "rename")
        self.save = button("另存补名副本", self.save_as, "primary", "sheet")
        bottom.addWidget(self.ai)
        bottom.addWidget(self.save)
        self.outer.addLayout(bottom)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.height() < 610 or self.width() < 760
        if hasattr(self, "explain"):
            self.outer.setContentsMargins(*((10, 8, 10, 8) if compact else (22, 18, 22, 16)))
            self.outer.setSpacing(5 if compact else 11)
            self.inputs.setContentsMargins(*((10, 6, 10, 6) if compact else (16, 12, 16, 12)))
            self.box.setContentsMargins(*((8, 5, 8, 5) if compact else (14, 12, 14, 12)))
            self.explain.setFixedHeight(61 if compact else 94)
            self.subtitle.setVisible(not compact)

    def browse(self, ref):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择已命名的参考文件" if ref else "选择要补名的表格",
            "",
            "参考文件 (*.csv *.xlsx *.dxf *.dwg)" if ref else "明细表 (*.csv *.xlsx)",
        )
        if path:
            self.assign(path, ref)

    def last_output(self):
        result = self.owner.results.current
        if not result:
            QMessageBox.information(
                self, "没有可用的参考", "请先在工作台导出一份图纸，或直接选择本机参考文件。"
            )
            return
        self.assign(Path(result.folder) / result.workbook, True)

    def drop_files(self, paths):
        paths = [Path(p) for p in paths]
        tables = [p for p in paths if p.suffix.lower() in (".csv", ".xlsx")]
        drawings = [p for p in paths if p.suffix.lower() in (".dxf", ".dwg")]
        if len(paths) > 2 or len(drawings) > 1 or len(tables) + len(drawings) != len(paths):
            QMessageBox.information(
                self, "请核对文件", "请拖入一张 CSV / XLSX 表格，可同时选择一份表格或 DWG、DXF 作参考。"
            )
            return
        if tables and not self.assign(tables[0]):
            return
        if drawings or len(tables) == 2:
            self.assign(drawings[0] if drawings else tables[1], True)

    def assign(self, path, ref=False):
        value = str(path) if path else ""
        control = self.reference if ref else self.source
        if value == control.text():
            return True
        if not self.discard():
            return False
        control.setText(value)
        control.setToolTip(value)
        control.setCursorPosition(len(value))
        self.model.use(None)
        self.inspect.setEnabled(bool(self.source.text()))
        return True

    def discard(self):
        if not (self.model.accepted or self.model.manual):
            return True
        return (
            QMessageBox.question(
                self,
                "重新分析",
                "更换文件会清除当前勾选和手动填写的名称。继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def analyze(self):
        if self.source.text() and self.discard():
            self.job.start(
                plan_names,
                Path(self.source.text()),
                Path(self.reference.text()) if self.reference.text() else None,
            )

    def loaded(self, plan):
        self.search.clear()
        self.filter.setCurrentIndex(0)
        self.model.use(plan)
        if self.model.items:
            self.table.selectRow(0)
        if plan.source.skipped:
            self.subtitle.setText("  ".join(plan.source.skipped[:3]))
        else:
            self.subtitle.setText(
                "勾选后另存副本。双击名称可选择候选或自行填写。分值表示证据强弱，名称有分歧时需人工选择。"
            )

    def filter_list(self, *args):
        if self.model.plan is not None:
            self.model.apply_filter(self.filter.currentIndex(), self.search.text())
            if self.model.visible:
                self.table.selectRow(0)
            else:
                self.explain.clear()

    def counts(self):
        n = len(self.model.items)
        showing = len(self.model.visible)
        selected = len(self.model.accepted)
        self.table.setVisible(n > 0)
        self.explain.setVisible(n > 0)
        self.empty.setVisible(n == 0)
        self.report.setEnabled(n > 0)
        self.save.setEnabled(selected > 0)
        self.ai.setEnabled(showing > 0)
        self.confirm.setEnabled(showing > 0)
        self.clear.setEnabled(selected > 0)
        self.metrics.setText(f"显示 {showing:,} / {n:,} 个缺名行    ·    已采纳 {selected:,} 条")
        if not self.model.plan:
            self.blank_title.setText("从现有表格开始")
            self.blank_msg.setText("即使只有长短边、数量和备注，也可以保留原数据并追加部件名称列。")
            self.metrics.setText("原表只读    ·    默认在本机分析")
        elif not n:
            self.blank_title.setText("没有需要补充的名称")
            self.blank_msg.setText("已跳过已有名称、公式和合并区域。原表没有改动。")
        if self.model.plan:
            if self.model.ai:
                self.method.setText(f"AI 候选 {len(self.model.ai)} 条")
            else:
                self.method.setText(f"本地建议 {len(self.model.plan.suggestions)} 条")
        else:
            self.method.setText("本地分析")
        self.details(self.table.currentIndex())

    def selection(self, *_):
        selected_count = len(self.table.selectionModel().selectedRows())
        self.ai.setToolTip(
            "预览选中行，也可切换为当前筛选。"
            if selected_count
            else "一次可预览当前筛选中最多 240 行未采纳的候选。"
        )

    def details(self, index, *_):
        if index.isValid() and index.row() < len(self.model.visible):
            row = self.model.visible[index.row()]
            self.explain.setPlainText(self.model.description(row))
        else:
            self.explain.setPlainText("选择一行查看依据。")

    def double_click(self, index):
        if index.column() not in (0, 2):
            self.table.edit(self.model.index(index.row(), 2))

    def ask_ai(self):
        selection = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        excluded = self.model.accepted | self.model.manual.keys()
        rows = [r for r in self.model.visible if r.key not in excluded]
        selected = [self.model.visible[i] for i in selection if self.model.visible[i].key not in excluded]
        if not rows:
            QMessageBox.information(self, "无需请求", "当前范围内没有未采纳且可供 AI 判断的行。")
            return
        dialog = ProviderDialog(
            self, rows, self.config, selected, folder=self.local_folder, offline=self.local_mode
        )
        accepted = dialog.exec() == QDialog.Accepted
        self.local_folder = dialog.files.folder
        self.local_mode = dialog.local_inference
        dialog.deleteLater()
        if not accepted:
            return
        if self.local_mode:
            from drawing.naming.offline import infer

            from .local_files import Operation

            result = Operation(self, "本机 AI 补名", infer, self.local_folder, dialog.selected).run()
            if result is not None:
                self.ai_complete(result)
        else:
            self.config = dialog.config
            self.remote.start(request_prepared, self.config, dialog.selected)

    def ai_complete(self, result):
        self.model.apply_ai(result)
        if result:
            self.search.clear()
            self.filter.setCurrentIndex(5)
            self.filter_list()
        else:
            QMessageBox.information(self, "模型未给出建议", "本次没有返回可用名称，仍保留本地分析结果。")

    def export_review(self):
        plan = self.model.plan
        if not plan:
            return
        target = self.owner.output / (plan.source.path.stem + "_补名复核.xlsx")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "另存全部补名复核记录",
            str(target),
            "复核清单 (*.xlsx)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if path:
            saved = SaveJob(
                self,
                write_review,
                plan,
                Path(path).with_suffix(".xlsx"),
                self.model.changes(),
                dict(self.model.ai),
                dict(self.model.manual),
            ).run()
            if saved:
                QMessageBox.information(
                    self,
                    "复核清单已保存",
                    f"清单包含全部 {len(self.model.items)} 条记录和采纳状态。原表保持不变。\n{saved}",
                )

    def save_as(self):
        if not self.model.plan:
            return
        source = self.model.plan.source
        ext = source.path.suffix.lower()
        target = self.owner.output / (source.path.stem + "_已补名称" + ext)
        path, _ = QFileDialog.getSaveFileName(
            self, "另存补名副本", str(target), f"补名副本 (*{ext})", options=QFileDialog.DontConfirmOverwrite
        )
        if not path:
            return
        changes = self.model.changes()
        saved = SaveJob(self, write_names, source, changes, Path(path).with_suffix(ext)).run()
        if not saved:
            return
        QMessageBox.information(
            self, "补名完成", f"已核对原始字段与公式，保存 {len(changes)} 条已采纳名称。\n{saved}"
        )

    def stop(self):
        self.job.stop()
        self.remote.stop()
