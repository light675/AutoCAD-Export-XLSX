# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""将模型原话和图纸实测并排显示。只展示意见，不提供覆盖测量的操作。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHeaderView,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
)

from desktop_style import Choice, button, field, label, labeled, layout
from drawing.millwork.evidence import Review
from drawing.millwork.inspection import Audit


class FeedbackDialog(QDialog):
    def __init__(self, owner, audit: Audit, review: Review, *, preview=True):
        super().__init__(owner)
        self.setWindowTitle("板件交叉复核")
        screen = self.screen().availableGeometry()
        self.resize(min(950, screen.width() - 40), min(720, screen.height() - 64))
        self.solids = [
            (kind, reading.model.groups() if reading.model else {})
            for kind, reading in (("DXF", audit.formulas), ("DWG", audit.measurements))
        ]
        self.rows = sorted(
            review.lines(audit), key=lambda r: (r[5] != "结论冲突", r[1] == "一致", r[2] == "一致", r[0])
        )
        self.pending = sum(r[1] != "一致" or r[2] != "一致" for r in self.rows)
        outer = layout(self, vertical=True, margin=17, gap=9)
        row = layout()
        row.addWidget(label("板件交叉复核", "h2"))
        row.addStretch()
        row.addWidget(label(f"{len(self.rows)} 个板号    /    {self.pending} 个待核", "tag"))
        outer.addLayout(row)
        self.model = label("复核来源    " + review.model, "detail", wrap=True)
        outer.addWidget(self.model)
        tip = f"另有 {len(audit.errors)} 处测量异常。请查看核验提示。" if audit.errors else ""
        if audit.views and audit.views.changes:
            tip += f"另有 {len(audit.views.changes)} 处图面差异，请单独查看「图面核对」。"
        outer.addWidget(
            label(
                tip + "来源名称和理由由提交方填写。请对照实测依据确认，程序会保留每一项差异。",
                "note",
                wrap=True,
            )
        )
        toolbar = layout()
        self.filter = Choice()
        self.filter.addItems(["全部板号", "有待核项", "结论冲突", "程序判为差异", "AI 建议核查"])
        if self.pending:
            self.filter.setCurrentIndex(1)
        toolbar.addWidget(self.filter)
        self.search = field("查找板号、板件名称、意见或实测值")
        toolbar.addWidget(self.search, 1)
        self.count = label("", "small")
        toolbar.addWidget(self.count)
        outer.addLayout(toolbar)
        self.table = QTableWidget(0, 5)
        t = self.table
        t.setHorizontalHeaderLabels(["板号", "程序", "AI 意见", "结论对照", "实测摘要"])
        t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        t.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        for col, width in enumerate((97, 82, 95, 112)):
            t.setColumnWidth(col, width)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setDefaultSectionSize(33)
        t.verticalHeader().hide()
        t.setMinimumHeight(78)
        outer.addWidget(t, 2)
        details = layout(gap=12)
        self.basis = QPlainTextEdit()
        self.explanation = QPlainTextEdit()
        for panel, title in [
            (self.basis, "程序实测依据    DXF → DWG"),
            (self.explanation, "AI 原话    需核对"),
        ]:
            panel.setReadOnly(True)
            panel.setAccessibleName(title)
            panel.setMinimumHeight(76)
            details.addLayout(labeled(title, panel), 1)
        outer.addLayout(details, 1)
        line = layout()
        line.addWidget(
            label(
                "每次生成独立报告，保留原始图纸和表格。" if preview else "此处显示上次保存的复核意见。",
                "small",
                wrap=True,
            ),
            1,
        )
        line.addWidget(button("取消" if preview else "关闭", self.reject, "flat"))
        if preview:
            line.addWidget(button("另存复核报告", self.accept, "primary", "sheet"))
        outer.addLayout(line)
        t.currentCellChanged.connect(self.show_line)
        self.search.textChanged.connect(self.refresh)
        self.filter.currentIndexChanged.connect(self.refresh)
        self.refresh()

    @Slot(int)
    @Slot(str)
    def refresh(self, *_):
        ix = self.filter.currentIndex()
        needle = self.search.text().strip().casefold()
        self.filtered = [
            r
            for r in self.rows
            if (True, r[1] != "一致" or r[2] != "一致", r[5] == "结论冲突", r[1] == "差异", r[2] != "一致")[
                ix
            ]
            and needle in " ".join(r).casefold()
        ]
        t = self.table
        t.blockSignals(True)
        t.setUpdatesEnabled(False)
        t.setRowCount(len(self.filtered))
        for n, (code, program, ai, _reason, basis, outcome) in enumerate(self.filtered):
            for col, text in enumerate((code, program, ai, outcome, basis.splitlines()[0])):
                item = QTableWidgetItem(text)
                if text in {"差异", "结论冲突", "需复核"}:
                    item.setForeground(QColor("#A52A24" if text != "需复核" else "#985000"))
                    item.setBackground(QColor("#FCEAE8" if text != "需复核" else "#FFF1D7"))
                t.setItem(n, col, item)
        if self.filtered:
            t.setCurrentCell(0, 0)
        t.setUpdatesEnabled(True)
        t.blockSignals(False)
        self.count.setText(f"显示 {len(self.filtered)} 条")
        self.show_line()

    @Slot(int, int, int, int)
    def show_line(self, *_):
        i = self.table.currentRow()
        if 0 <= i < len(self.filtered):
            code, _, _, reason, basis, _ = self.filtered[i]

            def vector(data):
                return " / ".join(f"{v:.3f}".rstrip("0").rstrip(".") for v in data)

            info = [f"{code}    {basis}"]
            for title, objects in self.solids:
                for part in objects.get(code, ()):
                    hinge = {"left": "  左铰链", "right": "  右铰链"}.get(part.hinge, "")
                    info.append(f"{title}  #{part.handle}  {part.cabinet}  中心 {vector(part.center)}{hinge}")
                    info.append("三轴跨度  " + vector(part.size))
            self.basis.setPlainText("\n".join(info))
            self.explanation.setPlainText(reason)
        else:
            self.basis.clear()
            self.explanation.clear()
