# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从一条问题或导出明细，回到同一 DXF 布局的来源。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QTableView,
)

from desktop_results import Grid
from desktop_style import Choice, button, field, frame, label, layout
from drawing.locator.index import decode, locate, tag

from .plan_canvas import PlanCanvas


class Locator(QDialog):
    def __init__(self, owner, payload, row):
        super().__init__(owner)
        self.sheets = decode(payload)
        if not self.sheets:
            raise ValueError("未保存可定位的图形。")
        self.row = row
        self.hit = locate(self.sheets, row)
        self.setWindowTitle("图纸定位")
        self.setObjectName("page")
        screen = self.screen().availableGeometry()
        self.resize(min(1280, screen.width() - 32), min(822, screen.height() - 58))
        box = layout(self, vertical=True, margin=14, gap=9)
        header = layout(gap=9)
        header.addWidget(label("图纸定位", "h2"))
        self.layouts = Choice()
        self.layouts.addItems([s.name for s in self.sheets])
        self.layouts.setCurrentIndex(self.hit.sheet)
        self.layouts.setAccessibleName("浏览图纸布局")
        self.layouts.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.layouts.setMinimumWidth(112)
        self.layouts.setMaximumWidth(270)
        header.addWidget(self.layouts, 1)
        header.addStretch()
        self.reset = button("回到来源", self.back, "flat", "back")
        header.addWidget(self.reset)
        self.enlarge = button("放大所选", lambda: self.canvas.fit(self.canvas.selected))
        self.frame_btn = button("所属图框", self.show_frame)
        header.addWidget(self.enlarge)
        header.addWidget(self.frame_btn)
        header.addWidget(button("全图", lambda: self.canvas.fit()))
        box.addLayout(header)
        center = layout(gap=10)
        left = frame()
        left.setMinimumWidth(293)
        left.setMaximumWidth(375)
        sidebar = layout(left, vertical=True, margin=11, gap=8)
        self.notice = label("", "good", wrap=True)
        sidebar.addWidget(self.notice)
        filterbar = layout(gap=6)
        self.kind = Choice()
        self.kind.setFixedWidth(94)
        self.kind.setAccessibleName("按来源类型筛选")
        self.query = field("搜编号、原文、图层或句柄")
        filterbar.addWidget(self.kind)
        filterbar.addWidget(self.query, 1)
        sidebar.addLayout(filterbar)
        self.model = Grid()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(31)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setMinimumHeight(74)
        sidebar.addWidget(self.table, 1)
        detail_header = layout()
        self.count = label("", "small")
        detail_header.addWidget(self.count, 1)
        self.copy = button(
            "复制详情", lambda: QApplication.clipboard().setText(self.detail.toPlainText()), "flat", "copy"
        )
        detail_header.addWidget(self.copy)
        sidebar.addLayout(detail_header)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAcceptDrops(False)
        self.detail.setFixedHeight(148 if self.height() >= 650 else 104)
        self.detail.setStyleSheet(
            "QPlainTextEdit{font-size:13px;background:#EEF5F2;border:none;padding:6px;}"
        )
        sidebar.addWidget(self.detail)
        center.addWidget(left, 2)
        drawing = frame()
        section = layout(drawing, vertical=True, margin=6, gap=6)
        self.canvas = PlanCanvas()
        section.addWidget(self.canvas, 1)
        bar = layout(gap=4)
        bar.addWidget(label("拖动平移，滚轮缩放，单击选中，双击放大。", "small", wrap=True), 1)
        for text, amount in (("缩小", 0.7), ("放大", 1.4)):
            bar.addWidget(button(text, lambda checked=False, k=amount: self.canvas.zoom(k), "flat"))
        section.addLayout(bar)
        center.addWidget(drawing, 5)
        box.addLayout(center, 1)
        footer = layout()
        self.limits = label("", "note", wrap=True)
        footer.addWidget(self.limits, 1)
        footer.addWidget(button("完成", self.accept, "primary"))
        box.addLayout(footer)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(130)
        self.timer.timeout.connect(self.refresh)
        self.layouts.currentIndexChanged.connect(self.change_layout)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.query.textEdited.connect(self.search_all)
        self.query.textChanged.connect(lambda: self.timer.start())
        self.table.selectionModel().currentRowChanged.connect(self.selection)
        self.canvas.picked.connect(self.pick)
        self.still = False
        self.change_layout(self.hit.sheet)

    def change_layout(self, index):
        self.sheet = self.sheets[index]
        self.match = locate([self.sheet], self.row)
        self.canvas.load(self.sheet, self.match.indices)
        self.rows = [[m.kind, m.title, m.label] for m in self.sheet.marks]
        self.notice.setText(
            f"{self.match.reason}  ·  {len(self.match.indices)} 处"
            if self.match.indices
            else self.match.reason
        )
        self.kind.blockSignals(True)
        self.kind.clear()
        self.kind.addItems(
            (["来源"] if self.match.indices else []) + ["全部", "文字", "图框", "板件", "图块"]
        )
        self.kind.blockSignals(False)
        self.query.clear()
        self.limits.setText(
            ("已达预览上限，部分内容省略。 " if self.sheet.limited else "")
            + "绿色为图框，橙色为所选，蓝色为其他来源。简图省略填充、外参和部分样式，请以 CAD 原图为准。"
        )
        self.refresh()

    def back(self):
        if self.layouts.currentIndex() != self.hit.sheet:
            self.layouts.setCurrentIndex(self.hit.sheet)
        else:
            self.kind.blockSignals(True)
            self.kind.setCurrentIndex(0)
            self.kind.blockSignals(False)
            self.query.clear()
            self.refresh()

    def search_all(self, value):
        if value and self.kind.currentText() == "来源":
            self.kind.blockSignals(True)
            self.kind.setCurrentText("全部")
            self.kind.blockSignals(False)

    def refresh(self):
        self.timer.stop()
        key = tag(self.query.text())
        kind = self.kind.currentText()
        indices = self.match.indices if kind == "来源" else range(len(self.rows))
        order = [
            i
            for i in indices
            if (kind in ("全部", "来源") or self.rows[i][0] == kind)
            and (not key or key in self.sheet.marks[i].search)
        ]
        self.model.set_data(["类别", "编号 / 句柄", "标注内容"], self.rows, order)
        self.table.setColumnWidth(0, 55)
        self.table.setColumnWidth(1, 102)
        self.table.scrollToTop()
        self.table.horizontalScrollBar().setValue(0)
        self.count.setText(f"显示 {len(order):,} / {len(self.rows):,} 处")
        self.copy.setEnabled(False)
        self.frame_btn.setEnabled(False)
        self.enlarge.setEnabled(False)
        self.canvas.select(None, zoom=not self.still)
        self.detail.setPlainText(
            "点击图上标注或选择列表中的一项。" if order else "没有匹配项。可切换至「全部」搜索。"
        )
        if order and not self.still and (key or kind != "全部"):
            self.table.selectRow(0)

    def selection(self, index):
        if not index.isValid() or index.row() >= len(self.model.order):
            return
        i = self.model.order[index.row()]
        self.canvas.select(i, zoom=not self.still)
        self.frame_index = self.sheet.frame_for(i)
        self.frame_btn.setEnabled(self.frame_index is not None)
        if self.frame_index is not None and not self.still:
            target = self.canvas.plan.items[i]
            frame = self.canvas.plan.items[self.frame_index]
            # 内容较稀疏的小图框直接看全框，大图框先看可读的原文。
            if target.lines and max(frame.bounds.width(), frame.bounds.height()) < 65 * target.mark.height:
                self.canvas.fit(self.frame_index)
        self.copy.setEnabled(True)
        self.enlarge.setEnabled(True)
        mark = self.sheet.marks[i]
        frame_id = self.sheet.marks[self.frame_index].name if self.frame_index is not None else "框外"
        extra = f"  ·  {mark.name}" if mark.kind == "图块" else ""
        self.detail.setPlainText(
            f"{mark.text}\n\n{frame_id}  ·  {mark.layer}{extra}\n"
            f"句柄  {mark.handle}\nX  {mark.x:,.2f}    Y  {mark.y:,.2f} mm"
        )

    def show_frame(self):
        if self.frame_btn.isEnabled():
            self.canvas.fit(self.frame_index)

    def pick(self, index):
        self.still = True
        try:
            if index not in self.model.order:
                self.kind.blockSignals(True)
                self.kind.setCurrentText("全部")
                self.kind.blockSignals(False)
                self.query.clear()
                self.refresh()
            row = self.model.order.index(index)
            self.table.selectRow(row)
            self.table.scrollTo(self.model.index(row, 0))
        finally:
            self.still = False


def open_locator(owner, payload, row):
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        dialog = Locator(owner, payload, row)
    except Exception as exc:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(owner, "无法显示简图", f"定位预览不可用，明细与工作簿仍可查看。\n{exc}")
        return
    QApplication.restoreOverrideCursor()
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
