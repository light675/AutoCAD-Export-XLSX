# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""扫描表格对齐。上方拖动分隔线，下方点列头指定对应字段，用户确认后只加入待核。"""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHeaderView,
    QMenu,
    QMessageBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from desktop_style import Choice, button, label, layout
from drawing.columns import DIMS
from drawing.scans.grid import LABELS, Area, Layout, Occupied, accept, infer, preview, reread_area

from .column_guides import GuideView
from .tasks import ReaderJob

PRESETS = (
    ("编号 · 名称 · 长 · 宽 · 厚 · 件数", ("部件编号", "部件名称", *DIMS, "数量")),
    ("序号 · 编号 · 名称 · 长 · 宽 · 厚 · 件数", ("", "部件编号", "部件名称", *DIMS, "数量")),
    ("名称 · 长 · 宽 · 厚 · 件数", ("部件名称", *DIMS, "数量")),
    ("编号 · 长 · 宽 · 厚 · 件数", ("部件编号", *DIMS, "数量")),
    ("长 · 宽 · 厚 · 件数", (*DIMS, "数量")),
    ("编号 · 名称 · 规格 · 件数", ("部件编号", "部件名称", "规格", "数量")),
    ("名称 · 规格 · 件数", ("部件名称", "规格", "数量")),
)


def caption(name):
    return name.replace("(mm)", "") or "忽略"


class GridDialog(QDialog):
    def __init__(self, owner, area: Area):
        super().__init__(owner)
        self.setWindowTitle("框选表格 · 第 " + str(area.page) + " 页")
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1060, screen.width() - 36), min(800, screen.height() - 56))
        self.review = owner.review
        self.rows = owner.rows
        self.area = area
        self.occupied = Occupied(owner.review, owner.rows, area.page)
        self.keys = []
        self.reader = ReaderJob(self, "正在重新识别选中区域…")
        self.reader.completed.connect(self.show_reread)
        self.items = []
        self.marked = {}
        outer = layout(self, vertical=True, margin=17, gap=9)
        head = layout(gap=8)
        head.addWidget(label("分列与字段", "heading"))
        head.addWidget(
            label("拖动竖线分列，双击加线，右键移除。点下方列名可更改字段。", "small", wrap=True), 1
        )
        head.addWidget(button("放大重读", self.reread, "flat", "search"))
        head.addWidget(button("重置分列", self.reset, "flat"))
        outer.addLayout(head)
        panels = QSplitter(Qt.Vertical)
        self.view = GuideView(owner.image.area_pixmap(area.rect), area.rect)
        self.view.editor.edited.connect(self.update_layout)
        self.view.editor.row_clicked.connect(self.pick)
        panels.addWidget(self.view)
        lower = QWidget()
        body = layout(lower, vertical=True, gap=6)
        options = layout(gap=8)
        options.addWidget(label("列顺序", "lead"))
        self.preset = Choice()
        self.preset.addItem("按原表指定字段")
        for title, keys in PRESETS:
            self.preset.addItem(title, keys)
        self.preset.activated.connect(self.use_preset)
        options.addWidget(self.preset, 1)
        options.addWidget(label("默认单位", "small"))
        self.units = Choice()
        for title, unit in [("毫米", "mm"), ("厘米", "cm"), ("米", "m")]:
            self.units.addItem(title, unit)
        self.units.currentIndexChanged.connect(self.refresh)
        options.addWidget(self.units)
        options.addWidget(button("选新行", lambda: self.check(True), "flat"))
        options.addWidget(button("全不选", lambda: self.check(False), "flat"))
        body.addLayout(options)
        self.table = QTableWidget()
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(31)
        self.table.setMinimumHeight(112)
        self.table.horizontalHeader().setSectionsClickable(True)
        self.table.horizontalHeader().sectionClicked.connect(self.menu)
        self.table.currentCellChanged.connect(self.highlight)
        self.table.itemChanged.connect(self.toggle)
        body.addWidget(self.table, 1)
        self.line = label("", "detail", wrap=True)
        body.addWidget(self.line)
        panels.addWidget(lower)
        panels.setChildrenCollapsible(False)
        panels.setSizes([290, 335])
        outer.addWidget(panels, 1)
        self.hint = label("", "note", wrap=True)
        outer.addWidget(self.hint)
        actions = layout(gap=8)
        self.count = label("", "lead", wrap=True)
        actions.addWidget(self.count, 1)
        actions.addWidget(button("取消", self.reject))
        self.apply = button("加入待核", self.save, "primary", "ok")
        actions.addWidget(self.apply)
        outer.addLayout(actions)
        for control in self.findChildren(type(self.apply)):
            control.setAutoDefault(False)
        self.reset()

    def reset(self):
        self.marked.clear()
        self.update_layout(infer(self.area))

    def show_reread(self, area):
        self.area = area
        self.reset()

    def reread(self):
        page = self.area.page
        p = self.review.pages[page]
        size = p["像素宽"], p["像素高"]
        self.reader.start(reread_area, self.review.image(page), page, size, self.area.rect)

    def update_layout(self, columns):
        self.preset.setCurrentIndex(0)
        self.view.editor.reset(columns)
        self.refresh()

    def use_preset(self, index):
        if index == 0:
            return
        fields = PRESETS[index - 1][1]
        layout = self.view.editor.current
        count = len(layout.names)
        if len(fields) > count:
            self.hint.setText(f"这个顺序需要 {len(fields)} 列，目前有 {count} 列。可在图中双击加分隔线。")
            self.preset.setCurrentIndex(0)
            return
        keys = fields + ("",) * (count - len(fields))
        units = tuple(u if keys[i] == layout.names[i] else "" for i, u in enumerate(layout.units))
        self.view.editor.reset(Layout(layout.cuts, keys, units))
        self.refresh()

    def menu(self, index):
        if index == 0:
            return
        col = index - 1
        hdr = self.table.horizontalHeader()
        menu = QMenu(self)
        active = self.view.editor.current.names[col]
        for key in LABELS:
            action = menu.addAction(caption(key))
            action.setCheckable(True)
            action.setChecked(key == active)
            action.triggered.connect(lambda checked=False, x=key: self.assign(col, x))
        menu.exec(hdr.mapToGlobal(QPoint(hdr.sectionViewportPosition(index), hdr.height())))
        menu.deleteLater()

    def assign(self, index, key):
        layout = self.view.editor.current
        fields = list(layout.names)
        units = list(layout.units or ("",) * len(fields))
        if fields[index] != key:
            fields[index], units[index] = key, ""
        self.update_layout(Layout(layout.cuts, tuple(fields), tuple(units)))

    def refresh(self, *_):
        columns = self.view.editor.current
        self.items, message = preview(self.area, columns, self.occupied, self.units.currentData())
        self.view.editor.bounds = [item.rect for item in self.items]
        current = max(0, self.table.currentRow())
        t = self.table
        t.blockSignals(True)
        t.clear()
        titles = ["加入 / 状态"]
        for i, key in enumerate(columns.names):
            unit = columns.units[i] if columns.units and key in (*DIMS, "规格") else ""
            titles.append(f"{chr(65 + i)}  {caption(key)}{(' · ' + unit) if unit else ''}  ▾")
        t.setColumnCount(len(titles))
        t.setHorizontalHeaderLabels(titles)
        t.setRowCount(len(self.items))
        self._widths()
        for i, item in enumerate(self.items):
            status = QTableWidgetItem(item.reason)
            status.setToolTip(item.reason)
            if item.selection:
                status.setFlags(status.flags() | Qt.ItemIsUserCheckable)
                checked = self.marked.get(i, item.replace is None)
                status.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                status.setForeground(QColor("#006D57" if item.reason == "可加入" else "#945700"))
            else:
                status.setForeground(QColor("#74837F"))
            t.setItem(i, 0, status)
            for j, value in enumerate(item.cells, 1):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                if not columns.names[j - 1]:
                    cell.setForeground(QColor("#778786"))
                elif not value:
                    cell.setBackground(QColor("#FFF2DD"))
                t.setItem(i, j, cell)
        t.blockSignals(False)
        self.hint.setText(
            message or "按图核对分列结果。已有待核行默认不替换，手改过、已计入或排除的行将跳过。"
        )
        self.pick(min(current, len(self.items) - 1))
        self.count_rows()

    def _widths(self):
        table = self.table
        n = table.columnCount()
        if n <= 1:
            return
        width = table.viewport().width()
        base = [
            min(
                170, max(72, table.fontMetrics().horizontalAdvance(table.horizontalHeaderItem(c).text()) + 22)
            )
            for c in range(1, n)
        ]
        status = min(165, max(110, width - sum(base) - 4))
        spare = max(0, width - sum(base) - status - 4) // len(base)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        table.setColumnWidth(0, status)
        for i, b in enumerate(base, 1):
            table.setColumnWidth(i, b + spare)
        if sum(base) + status < width:
            table.horizontalHeader().setSectionResizeMode(n - 1, QHeaderView.Stretch)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "table"):
            self._widths()

    def pick(self, row):
        self.table.selectRow(row)
        self.highlight(row)

    def highlight(self, row, *_):
        if not 0 <= row < len(self.items):
            return
        item = self.items[row]
        self.view.select(item.rect)
        if item.selection:
            record = item.selection.records[0]
            dims = " × ".join(record.get(k) or "?" for k in DIMS)
            code = record.get("部件编号") or "无编号"
            name = record.get("部件名称") or "名称待补"
            qty = record.get("数量") or "?"
            self.line.setText(
                f"第 {row + 1} 行    {code[:30]}    {name[:45]}    {dims[:60]} mm    {qty[:18]} 件"
            )
        else:
            self.line.setText(f"第 {row + 1} 行    {item.reason}    " + "  ".join(item.cells)[:96])

    def selected(self):
        return [
            item
            for i, item in enumerate(self.items)
            if item.selection and self.table.item(i, 0).checkState() == Qt.Checked
        ]

    def toggle(self, item):
        if item.column() == 0:
            self.marked[item.row()] = item.checkState() == Qt.Checked
            self.count_rows()

    def check(self, enabled):
        for i, item in enumerate(self.items):
            if item.selection:
                self.marked[i] = enabled and item.replace is None
        self.refresh()

    def count_rows(self):
        chosen = self.selected()
        changes = sum(item.replace is not None for item in chosen)
        self.count.setText(f"已选 {len(chosen)} 行    新增 {len(chosen) - changes}    替换 {changes}")
        self.apply.setEnabled(bool(chosen))

    def save(self):
        selected = self.selected()
        changes = sum(t.replace is not None for t in selected)
        if (
            changes
            and QMessageBox.question(
                self,
                "确认替换",
                f"将替换 {changes} 条未修改的待核候选，识别原文仍会保留。是否继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        try:
            self.keys = accept(self.review, self.rows, selected)
        except ValueError as exc:
            QMessageBox.warning(self, "无法加入", str(exc))
            return
        self.accept()

    def reject(self):
        self.reader.stop()
        super().reject()
