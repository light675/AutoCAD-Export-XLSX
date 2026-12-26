# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把试画后的补充说明与当前表单逐字段对照。旧值默认保留。"""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QDialog, QHeaderView, QTableWidget, QTableWidgetItem

from desktop_style import button, label, layout
from drawing.millwork.amendments import Proposal
from drawing.millwork.fields import INDEX


def _value(value):
    if value is None or value == "":
        return "—"
    return f"{value:.3f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)


class ChangesDialog(QDialog):
    def __init__(self, owner, proposal: Proposal):
        super().__init__(owner)
        self.setWindowTitle("补充当前需求")
        screen = self.screen().availableGeometry()
        self.resize(min(885, screen.width() - 35), min(575, screen.height() - 64))
        self.proposal = proposal
        self.payload = None
        body = layout(self, vertical=True, margin=16, gap=10)
        body.addWidget(label("仅合并勾选的字段", "h2"))
        body.addWidget(
            label(
                "按照墙号和构件编号匹配。改写原值需要逐项勾选。未提到的记录、材料和尺寸保留，合并后需重新检查和试画。",
                "note",
                wrap=True,
            )
        )
        table = QTableWidget(len(proposal.changes), 6)
        self.table = table
        table.setHorizontalHeaderLabels(["采用", "操作", "分组与编号", "字段", "原值", "建议值"])
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for col, width in enumerate((57, 70, 152, 114)):
            table.setColumnWidth(col, width)
        for col in (4, 5):
            table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Stretch)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(36)
        for row, c in enumerate(proposal.changes):
            target = INDEX[c.section].title + "  " + c.code
            for col, text in enumerate(("", c.action, target, c.label, _value(c.before), _value(c.after))):
                cell = QTableWidgetItem(text)
                if col == 0:
                    cell.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
                    cell.setCheckState(Qt.Unchecked if c.action == "改写" else Qt.Checked)
                elif col == 1:
                    cell.setForeground(QColor("#955300" if c.action == "改写" else "#006D5A"))
                else:
                    cell.setToolTip("<p>" + escape(text) + "</p>")
                table.setItem(row, col, cell)
        body.addWidget(table, 1)
        self.detail = label("", "note", wrap=True)
        body.addWidget(self.detail)
        foot = layout()
        self.count = label("", "small", wrap=True)
        foot.addWidget(self.count, 1)
        foot.addWidget(button("返回核对", self.reject, "flat"))
        self.use = button("合并到需求书", self.accept, "primary", "ok")
        foot.addWidget(self.use)
        body.addLayout(foot)
        table.itemChanged.connect(self.refresh)
        table.currentCellChanged.connect(self.show_current)
        if proposal.changes:
            table.setCurrentCell(0, 0)
        self.refresh()

    @Slot(int, int, int, int)
    def show_current(self, i, *_):
        if 0 <= i < len(self.proposal.changes):
            c = self.proposal.changes[i]
            self.detail.setText(f"{c.label}    {_value(c.before)[:120]}    →    {_value(c.after)[:120]}")

    @Slot(QTableWidgetItem)
    def refresh(self, *_):
        rows = [i for i in range(self.table.rowCount()) if self.table.item(i, 0).checkState() == Qt.Checked]
        changed = sum(self.proposal.changes[i].action == "改写" for i in rows)
        try:
            self.payload = self.proposal.apply(rows)
        except ValueError as exc:
            self.payload = None
            self.count.setText(str(exc))
        else:
            self.count.setText(f"选中 {len(rows)} 项，其中改写 {changed} 项    ·    长度按毫米")
        self.use.setEnabled(bool(self.payload and rows))

    def accept(self):
        if self.use.isEnabled() and self.payload:
            super().accept()
