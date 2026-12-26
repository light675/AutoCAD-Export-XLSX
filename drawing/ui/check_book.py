# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只读核验表。联动同板号的公式、实测、三维坐标、意见和墙面示意。"""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QMessageBox,
    QPlainTextEdit,
    QSplitter,
    QTableView,
    QWidget,
)

from desktop_style import Choice, button, field, label, layout
from drawing.millwork.results import ALERTS, FLAGS, CheckBook, Section, read_checks

from .save_job import SaveJob
from .wood_sketch import WallSketch

WIDTHS = {
    "板号": 92,
    "结论": 76,
    "状态": 76,
    "差异项": 126,
    "差值": 128,
    "DXF 标注": 235,
    "DWG 实测": 235,
    "AI 意见": 88,
    "结论对照": 98,
    "检查结果": 200,
    "具体说明": 580,
    "模型原话 · 请核对": 355,
    "程序实测依据    DXF → DWG": 328,
    "名称": 144,
    "部件名称": 145,
    "数量": 70,
    "材质饰面": 155,
    "实体句柄": 145,
    "DXF 代表点 X / Y": 195,
    "DWG 代表点 X / Y": 195,
}


class Rows(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.heads = ()
        self.rows = []

    def replace(self, section: Section, text, pending, code):
        self.beginResetModel()
        self.heads = section.heads
        self.rows = list(section.select(text, pending=pending, code=code))
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.heads)

    def headerData(self, ix, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            if orientation == Qt.Horizontal:
                return self.heads[ix]
            return str(self.rows[ix].source_row)
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        col = index.column()
        value = row.cells[col]
        if role == Qt.DisplayRole:
            return "  ".join(value.splitlines())
        if role == Qt.ToolTipRole:
            return value
        if role == Qt.TextAlignmentRole and self.heads[col] in FLAGS:
            return Qt.AlignCenter
        if role in (Qt.ForegroundRole, Qt.BackgroundRole):
            if self.heads[col] in FLAGS and value in ALERTS:
                error = value in {"差异", "结论冲突", "异常"}
                if role == Qt.ForegroundRole:
                    return QColor("#A52A24" if error else "#925007")
                return QColor("#FCE9E7" if error else "#FFF1D7")
            if row.flagged and not col and role == Qt.ForegroundRole:
                return QColor("#985000")
        return None


class CheckDialog(QDialog):
    def __init__(self, parent, book: CheckBook, plan=None):
        super().__init__(parent)
        self.setWindowTitle("双路核验 · " + book.path.name)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        screen = self.screen().availableGeometry()
        self.resize(min(1160, screen.width() - 45), min(805, screen.height() - 58))
        self.book, self.plan = book, plan
        self.fixed = ""
        self.refs = {p.code: p for p in plan.pieces} if plan else {}
        self.reasons = {}
        if "AI 复核" in book.sections:
            self.reasons = {r.code: r.cells[3] for r in book.sections["AI 复核"].entries if len(r.cells) > 3}

        outer = layout(self, vertical=True, margin=16, gap=9)
        head = layout()
        head.addWidget(label("双路核验", "h2"))
        head.addStretch()
        lines = book.sections["逐项核对"].entries
        changes = sum(r.cells[1] == "差异" for r in lines)
        views = book.sections.get("图面核对")
        n = str(sum(r.flagged for r in views.entries)) + " 处" if views else "未记录"
        self.status = label(
            f"板号 {len(lines)} 个    板件差异 {changes} 项    图面差异 {n}",
            "warning" if changes or n != "0 处" else "tag",
        )
        head.addWidget(self.status)
        outer.addLayout(head)

        row = layout(gap=8)
        self.pages = Choice()
        for name, tab in book.sections.items():
            row_text = f"{name}   ·   {len(tab.entries)}"
            self.pages.addItem(row_text, name)
        self.pages.setMinimumWidth(155)
        row.addWidget(self.pages)
        self.pending = QCheckBox("只看需关注")
        self.pending.setToolTip("本页异常、图面变化、核验提示，以及关联到待核板号的记录。")
        row.addWidget(self.pending)
        self.search = field("查找板号、名称、数值或句柄")
        self.search.setAccessibleName("搜索当前核验表")
        QShortcut("Ctrl+F", self, activated=self.search.setFocus)
        row.addWidget(self.search, 1)
        self.lock = button("跟踪板号", self.track, "flat")
        self.lock.setToolTip("锁定当前板号，再切换至实测索引、三维或 AI 复核。再次点击可取消。")
        row.addWidget(self.lock)
        outer.addLayout(row)
        self.tip = label("", "detail", wrap=True)
        outer.addWidget(self.tip)

        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        self.grid = QTableView()
        grid = self.grid
        self.model = Rows(grid)
        grid.setModel(self.model)
        grid.setSelectionBehavior(QAbstractItemView.SelectRows)
        grid.setSelectionMode(QAbstractItemView.SingleSelection)
        grid.setAlternatingRowColors(True)
        grid.setWordWrap(False)
        grid.setShowGrid(False)
        grid.setMinimumHeight(90)
        grid.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        grid.horizontalHeader().setStretchLastSection(True)
        grid.verticalHeader().setDefaultSectionSize(34)
        grid.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        grid.setAccessibleName("交叉核验工作表")
        grid.doubleClicked.connect(self.track)
        split.addWidget(grid)
        detail = QWidget()
        line = layout(detail, gap=13)
        self.sketch = WallSketch()
        self.sketch.setAccessibleName("所选板号的墙面设计位置")
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName("选中记录的原表字段与核验提示")
        self.detail.setMinimumHeight(80)
        line.addWidget(self.detail, 3)
        line.addWidget(self.sketch, 2)
        split.addWidget(detail)
        split.setSizes([380, 235])
        outer.addWidget(split, 1)
        bottom = layout()
        self.count = label("", "small", wrap=True)
        bottom.addWidget(self.count, 1)
        self.solids = button("三维对照", self.show_solids, "", "compare")
        self.solids.setVisible(any(s in self.book.sections for s in ("DXF 三维", "DWG 三维")))
        bottom.addWidget(self.solids)
        bottom.addWidget(button("打开原表", self.external, "", "sheet"))
        bottom.addWidget(button("关闭", self.accept, "primary"))
        outer.addLayout(bottom)
        self.pages.currentIndexChanged.connect(self.change_page)
        self.search.textChanged.connect(self.refresh)
        self.pending.toggled.connect(self.refresh)
        grid.selectionModel().currentRowChanged.connect(self.details)
        self.change_page()

    @property
    def section(self):
        return self.book.sections[self.pages.currentData()]

    def change_page(self, *_):
        for widget in (self.search, self.pending):
            widget.blockSignals(True)
        self.search.clear()
        self.pending.setChecked(False)
        for widget in (self.search, self.pending):
            widget.blockSignals(False)
        if self.section.title == "图面核对":
            self.fixed = ""
        self.tip.setText(self.section.tip[:300])
        self.refresh()
        for i, key in enumerate(self.section.heads):
            self.grid.setColumnWidth(i, WIDTHS.get(key, 110))
        self.grid.horizontalScrollBar().setValue(0)

    def refresh(self, *_):
        page = self.section
        self.model.replace(page, self.search.text(), self.pending.isChecked(), self.fixed)
        n = len(self.model.rows)
        flags = sum(row.flagged for row in self.model.rows)
        self.count.setText(
            f"显示 {n} / {len(page.entries)} 行    需关注 {flags} 行    左侧行号对应 Excel 原表"
        )
        if n:
            self.grid.setCurrentIndex(self.model.index(0, 0))
        self.details()

    def selected(self):
        pos = self.grid.currentIndex().row()
        return self.model.rows[pos] if 0 <= pos < len(self.model.rows) else None

    def track(self, *_):
        current = self.selected()
        self.fixed = "" if self.fixed or not current else current.code
        self.refresh()

    def details(self, *_):
        current = self.selected()
        code = current.code if current else ""
        self.lock.setText("取消 " + self.fixed if self.fixed else "跟踪板号")
        self.lock.setEnabled(bool(code or self.fixed))
        part = self.refs.get(code)
        self.sketch.setVisible(bool(part))
        if not current:
            self.detail.setPlainText("本页没有符合条件的记录。可切换工作表、清空搜索或取消跟踪。")
            return
        lines = []
        if part:
            lines.append(f"{code}    /    {part.wall}   {part.owner}    /    {part.material}   {part.grain}")
            self.sketch.display(self.plan, part.owner, code)
        if self.section.title != "核验提示":
            lines.extend("需关注    " + note for note in self.book.warnings.get(code, ()))
        if code in self.reasons and self.section.title != "AI 复核":
            lines.append("AI 理由    " + self.reasons[code])
        for key, value in zip(self.section.heads, current.cells):
            if value:
                lines.append(key + "    " + "  ".join(value.splitlines()))
        self.detail.setPlainText("\n".join(lines))

    def show_solids(self):
        from drawing.millwork.paired_solids import compare_solids

        from .paired_solids import SolidDialog

        try:
            items = compare_solids(self.book)
        except ValueError as exc:
            QMessageBox.warning(self, "无法加载实体", str(exc))
            return
        current = self.selected()
        code = current.code if current else ""
        handle = side = ""
        if current and self.section.title in ("DXF 三维", "DWG 三维"):
            handle = current.cells[3]
            side = "left" if self.section.title.startswith("DXF") else "right"
        popup = SolidDialog(self, items, code, handle, side)
        popup.exec()
        popup.deleteLater()

    def external(self):
        try:
            self.book.verify()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法打开", str(exc))
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.book.path))):
            QMessageBox.information(self, "未找到表格程序", "可继续使用本窗口查看核验明细。")


def show_book(parent, path, plan=None, expected=""):
    book = SaveJob(parent, read_checks, path, expected, caption="读取交叉核验各页与板号关联…").run()
    if book:
        dialog = CheckDialog(parent, book, plan)
        dialog.exec()
        dialog.deleteLater()
