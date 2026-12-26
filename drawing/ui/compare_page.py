# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""对照新旧图纸或明细。在同一屏查看两个版本的依据，只生成独立的复核清单。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QTableView,
    QWidget,
)

from desktop_results import Grid
from desktop_style import Choice, button, field, frame, label, layout
from drawing.revisions.match import compare_documents
from drawing.revisions.presentation import action_headline, brief, detail
from drawing.revisions.report import export_comparison
from drawing.scans.types import SCAN_SUFFIXES

from .save_job import SaveJob
from .tasks import ReaderJob


def read_pair(before, after, settings, left, right, catalog_only=False):
    first = replace(settings, worksheet=left)
    second = replace(settings, worksheet=right)
    return compare_documents(before, after, first, after_project=second, catalog_only=catalog_only)


class ComparePage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.setObjectName("page")
        self.owner = owner
        self.data = None
        self.reader = ReaderJob(self, "正在核对两版明细、工艺和处理状态…")
        self.reader.completed.connect(self.loaded)
        self.outer = layout(self, vertical=True, margin=(22, 18, 22, 16), gap=11)
        heading = layout()
        heading.addWidget(label("版本对照", "heading"))
        heading.addStretch()
        self.catalog = QCheckBox("只比目录")
        self.catalog.setToolTip("仅对照两份 CAD 的图纸目录、材料和设备标注。两侧均无板件时会自动切换。")
        self.catalog.toggled.connect(self.reset)
        heading.addWidget(self.catalog)
        self.demo = button("试用样例", self.sample, "flat", "sample")
        self.reverse = button("交换新旧", self.swap, "flat", "compare")
        self.run = button("开始对照", self.analyze, "primary", "search")
        for b in (self.demo, self.reverse, self.run):
            heading.addWidget(b)
        self.outer.addLayout(heading)
        self.note = label(
            "选择或依次拖入旧版和新版，可混合 DWG、DXF、CSV、XLSX、PDF 或图片。使用导出设置中的图层和扫描范围。",
            "note",
            wrap=True,
        )
        self.outer.addWidget(self.note)
        self.inputs = []
        self.sheets = []
        card = frame()
        self.files = layout(card, vertical=True, margin=(15, 11, 15, 11), gap=7)
        for i, name in enumerate(("旧版", "新版")):
            line = layout()
            line.addWidget(label(name, "field"))
            path = field("选择" + name + "图纸或板件表", 1024)
            path.setAccessibleName(name + "文件")
            path.setReadOnly(True)
            path.setClearButtonEnabled(False)
            path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            path.textChanged.connect(self.reset)
            self.inputs.append(path)
            line.addWidget(path, 1)
            sheet = field("工作表名 · 可选", 31)
            sheet.setFixedWidth(147)
            sheet.setAccessibleName(name + "工作表")
            sheet.setVisible(False)
            sheet.textChanged.connect(self.reset)
            self.sheets.append(sheet)
            line.addWidget(sheet)
            line.addWidget(button("选择", lambda _=False, i=i: self.choose(i), "flat", "folder"))
            self.files.addLayout(line)
        self.outer.addWidget(card)
        self.results()
        self.reset()

    def results(self):
        card = frame()
        self.body = layout(card, vertical=True, margin=(14, 10, 14, 10), gap=9)
        self.empty = QWidget()
        blank = layout(self.empty, vertical=True, gap=7)
        blank.addStretch()
        blank.addWidget(label("检查复尺前后的改动", "h2"), 0, Qt.AlignCenter)
        blurb = label(
            "比较每块板的尺寸、件数、材料和价格。两份 CAD 都没有板件时，自动对照图纸目录、材料和设备标注。",
            "note",
            wrap=True,
        )
        blurb.setAlignment(Qt.AlignCenter)
        blank.addWidget(blurb)
        blank.addStretch()
        self.body.addWidget(self.empty, 1)
        self.controls = QWidget()
        tools = layout(self.controls, gap=9)
        self.scope = Choice()
        self.scope.addItems(["只看差异", "新增", "减少", "变更", "待配对", "一致", "全部明细", "处理变化"])
        self.scope.setAccessibleName("比较范围")
        self.scope.currentIndexChanged.connect(self.apply_filter)
        tools.addWidget(self.scope)
        self.search = field("搜索编号、名称、尺寸或待核原因")
        self.search.textChanged.connect(self.apply_filter)
        self.search.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        tools.addWidget(self.search, 1)
        self.summary = label("", "detail")
        tools.addWidget(self.summary)
        self.body.addWidget(self.controls)
        self.split = QSplitter(Qt.Vertical)
        self.split.setChildrenCollapsible(False)
        self.grid = Grid()
        self.table = QTableView()
        self.table.setModel(self.grid)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(35)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self.table.selectionModel().currentRowChanged.connect(self.select)
        self.split.addWidget(self.table)
        pair = QWidget()
        panels = layout(pair, gap=11)
        self.left, self.right = QPlainTextEdit(), QPlainTextEdit()
        for name, panel in zip(("旧版", "新版"), (self.left, self.right), strict=True):
            panel.setReadOnly(True)
            panel.setAccessibleName(name + "明细")
            panel.setMinimumHeight(51)
            panels.addWidget(panel)
        self.split.addWidget(pair)
        self.split.setSizes([290, 176])
        self.body.addWidget(self.split, 1)
        self.outer.addWidget(card, 1)
        footer = layout()
        self.footer = label("", "note", wrap=True)
        self.footer.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.footer, 1)
        self.warnings = button("比较说明", self.explain, "flat", "help")
        self.save = button("导出对照表", self.export, "primary", "sheet")
        footer.addWidget(self.warnings)
        footer.addWidget(self.save)
        self.outer.addLayout(footer)

    def sample(self):
        from .examples import activate

        activate(self.owner, "catalog" if self.catalog.isChecked() else "compare")

    def reset(self, *_):
        self.data = None
        self.rows = []
        self.grid.set_data([], [], [])
        self.split.hide()
        self.controls.hide()
        self.empty.show()
        self.save.setEnabled(False)
        self.warnings.setEnabled(False)
        self.run.setEnabled(all(path.text() for path in self.inputs))
        self.footer.setToolTip("")
        self.footer.setText(
            "只比 DXF、DWG 的目录、材料和设备文字"
            if self.catalog.isChecked()
            else "原文件只读    ·    支持两张不同工作表"
        )
        self.reverse.setEnabled(any(path.text() for path in self.inputs))

    def choose(self, i):
        kinds = " ".join("*" + ext for ext in sorted({".csv", ".xlsx", ".dxf", ".dwg", *SCAN_SUFFIXES}))
        path, _ = QFileDialog.getOpenFileName(
            self, "选择" + ("新版" if i else "旧版"), "", f"图纸与明细 ({kinds})"
        )
        if path:
            self.assign(i, path)

    def assign(self, i, path):
        widget = self.inputs[i]
        value = str(path)
        widget.setText(value)
        widget.setToolTip(value)
        widget.setCursorPosition(len(value))
        self.sheets[i].clear()
        self.sheets[i].setVisible(value.lower().endswith(".xlsx"))

    def swap(self):
        files = [path.text() for path in self.inputs]
        names = [widget.text() for widget in self.sheets]
        for i in (0, 1):
            self.assign(i, files[1 - i])
            self.sheets[i].setText(names[1 - i])

    def drop_files(self, paths):
        if not 1 <= len(paths) <= 2 or any(
            Path(p).suffix.lower() not in {".csv", ".xlsx", ".dxf", ".dwg", *SCAN_SUFFIXES} for p in paths
        ):
            QMessageBox.information(self, "选择文件", "请拖入一至两个可读取的图纸、扫描件或明细表。")
            return
        if len(paths) == 1:
            self.assign(int(bool(self.inputs[0].text())), paths[0])
        else:
            for i, path in enumerate(paths):
                self.assign(i, path)

    def analyze(self):
        if not all(path.text() for path in self.inputs):
            return
        try:
            project = self.owner.settings.project(self.owner.details)
        except ValueError as exc:
            QMessageBox.warning(self, "请检查导出设置", str(exc))
            return
        project = replace(
            project,
            company="",
            contact="",
            company_phone="",
            company_address="",
            logo="",
            customer="",
            customer_phone="",
            address="",
            project="",
            note="",
            prices={},
        )
        self.reset()
        self.reader.start(
            read_pair,
            *(Path(p.text()) for p in self.inputs),
            project,
            *(s.text().strip() for s in self.sheets),
            self.catalog.isChecked(),
        )

    def loaded(self, data):
        self.scope.setCurrentIndex(0 if data.changed else 6)
        self.scope.model().item(7).setEnabled(not data.is_catalog)
        self.search.clear()
        self.data = data
        self.empty.hide()
        self.controls.show()
        self.split.show()
        self.save.setEnabled(True)
        self.warnings.setEnabled(True)
        self.warnings.setText(f"比较说明 ({len(data.warnings)})" if data.warnings else "比较说明")
        counts = data.counts
        self.summary.setText("   ".join(f"{s} {counts[s]}" for s in ("新增", "减少", "变更", "待配对")))
        self.summary.setToolTip(action_headline(data))
        self.rows = []
        for i, row in enumerate(data.changes, 1):
            part = row.current
            self.rows.append(
                [
                    row.status,
                    part.code or ("—" if data.is_catalog else ""),
                    part.section if data.is_catalog else part.name,
                    "、".join(row.fields),
                    brief(row, row.old),
                    brief(row, row.new),
                    row.reason,
                    str(i),
                ]
            )
        self.apply_filter()

    def apply_filter(self, *_):
        if not self.data:
            return
        term = self.search.text().casefold().strip()
        mode = self.scope.currentText()

        def visible(i):
            row = self.data.changes[i]
            if mode == "只看差异":
                if row.status == "一致":
                    return False
            elif mode == "处理变化":
                if not row.action_changed:
                    return False
            elif mode != "全部明细" and row.status != mode:
                return False
            if not term:
                return True
            if self.data.is_catalog:
                return (
                    term in " ".join([*self.rows[i], detail(row, row.old), detail(row, row.new)]).casefold()
                )
            return any(
                term in text.casefold()
                for text in (
                    self.rows[i]
                    + [
                        s
                        for p in (row.old, row.new)
                        if p
                        for s in (
                            p.name,
                            p.dimensions,
                            p.handle,
                            p.process,
                            p.title,
                            p.reason,
                            p.quantity_source,
                        )
                    ]
                )
            )

        indices = [i for i in range(len(self.rows)) if visible(i)]
        self.grid.set_data(
            [
                "状态",
                "编号",
                "清单类别" if self.data.is_catalog else "部件名称",
                "变动项",
                "旧版",
                "新版",
                "依据",
                "对照号",
            ],
            self.rows,
            indices,
        )
        widths = (
            (66, 74, 114, 88, 158, 158, 194, 72)
            if self.data.is_catalog
            else (75, 94, 135, 125, 185, 185, 255, 82)
        )
        for i, width in enumerate(widths):
            self.table.setColumnWidth(i, width)
        if indices:
            self.table.selectRow(0)
        else:
            self.left.setPlainText("当前筛选没有记录。")
            self.right.clear()
        if self.data.is_catalog:
            self.footer.setText(
                f"目录与材料    一致 {self.data.counts['一致']:,} 项    显示 {len(indices):,} 项    未比较板件和图形"
            )
            self.footer.setToolTip(action_headline(self.data))
            return
        self.footer.setToolTip("")
        if mode == "处理变化":
            self.footer.setText(action_headline(self.data) + f" 当前显示 {len(indices):,} 项。")
            return
        self.footer.setText(
            f"旧版 {len(self.data.before.parts):,} 行    ·    新版 {len(self.data.after.parts):,} 行    ·    显示 {len(indices):,} 项"
        )

    def select(self, index, *_):
        if self.data and index.isValid() and index.row() < len(self.grid.order):
            row = self.data.changes[self.grid.order[index.row()]]
            for name, panel, part in (("旧版", self.left, row.old), ("新版", self.right, row.new)):
                panel.setPlainText(name + "   " + detail(row, part))

    def explain(self):
        notes = [
            "对照当前两份文件中的拆单记录，保留长宽方向和明细次数。处理状态按本次导入规则判定。",
            "差异来自清单内容，也可能来自识别范围、漏读或版本选择。待配对项分开列示，不能作为增减量。",
        ]
        if self.data and self.data.is_catalog:
            notes = []
        if self.data:
            QMessageBox.information(
                self, "比较说明", "\n\n".join([action_headline(self.data), *notes, *self.data.warnings])
            )

    def export(self):
        if not self.data:
            return
        suffix = "_目录与材料对照.xlsx" if self.data.is_catalog else "_版本对照.xlsx"
        dest = self.owner.output / (self.data.after.path.stem + suffix)
        target, _ = QFileDialog.getSaveFileName(
            self, "保存版本对照表", str(dest), "工作簿 (*.xlsx)", options=QFileDialog.DontConfirmOverwrite
        )
        if target:
            saved = SaveJob(self, export_comparison, self.data, Path(target).with_suffix(".xlsx")).run()
            if saved:
                QMessageBox.information(
                    self, "版本对照表已保存", f"包含全部对照项和两版来源明细，原文件未改动。\n{saved}"
                )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "split"):
            return
        compact = self.height() < 645 or self.width() < 780
        self.outer.setContentsMargins(*((9, 8, 9, 8) if compact else (22, 18, 22, 16)))
        self.outer.setSpacing(5 if compact else 11)
        self.files.setContentsMargins(*((8, 6, 8, 6) if compact else (15, 11, 15, 11)))
        self.body.setContentsMargins(*((8, 5, 8, 5) if compact else (14, 10, 14, 10)))
        self.body.setSpacing(4 if compact else 9)
        self.note.setVisible(not compact)
        self.search.setPlaceholderText("搜索明细" if compact else "搜索编号、名称、尺寸或图框")
