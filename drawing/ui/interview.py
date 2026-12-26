# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从粘贴的沟通记录生成待核对的需求草稿。无凭证时可按字段标签离线整理。"""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHeaderView,
    QMessageBox,
    QPlainTextEdit,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from desktop_style import button, label, layout
from drawing.millwork.brief import read
from drawing.millwork.interview import SAMPLE, local_notes, numbered_text, request_notes

from .model_request import ModelRequest
from .tasks import ReaderJob


class Interview(QDialog):
    def __init__(self, parent, config, existing=None):
        super().__init__(parent)
        self.setWindowTitle("对话整理需求")
        area = self.screen().availableGeometry()
        self.resize(min(920, area.width() - 40), min(695, area.height() - 56))
        self.config = config
        self.payload = None
        self.existing = existing
        self.merged = False
        self.notes = None
        self.loading = False
        self.job = ReaderJob(self, "正在整理沟通记录，可以取消…")
        self.job.completed.connect(self.present)
        self.finished.connect(self.job.stop)
        outer = layout(self, vertical=True, margin=16, gap=10)
        row = layout()
        row.addWidget(label("对话整理需求", "h2"))
        row.addStretch()
        self.phase = label("1   粘贴沟通记录", "tag")
        row.addWidget(self.phase)
        outer.addLayout(row)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.stack.addWidget(self.record())
        self.stack.addWidget(self.candidates())

    def record(self):
        card = QWidget()
        box = layout(card, vertical=True, gap=10)
        box.addWidget(
            label(
                "粘贴已确认的沟通内容，按构件分行。可由 AI 整理自然语言，或参考示例，按“分组、编号、字段名和数值”离线提取。",
                "detail",
                wrap=True,
            )
        )
        self.text = QPlainTextEdit()
        self.text.setAccessibleName("需求沟通记录")
        self.text.setPlaceholderText(
            "柜体 C01，墙号 W01，左距 80，底高 0，宽高深 1.5×2.4×0.58米，每格3块层板，4扇门。\n连写尺寸须注明顺序。可用毫米、厘米或米，省略单位按毫米。"
        )
        self.text.textChanged.connect(self.count)
        box.addWidget(self.text, 1)
        self.info = label("", "note", wrap=True)
        box.addWidget(self.info)
        box.addWidget(
            label(
                "可按编号补充当前需求，也能建立新草稿。请删去无关身份信息和未采纳的旧方案，缺项可以稍后在表单补充。",
                "note",
                wrap=True,
            )
        )
        line = layout(gap=7)
        self.example = button("填写示例", self.insert_sample, "flat", "sample")
        line.addWidget(self.example)
        line.addStretch()
        line.addWidget(button("取消", self.reject, "flat"))
        self.offline = button("离线提取", self.local, "", "file")
        self.model = button("AI 整理", self.request, "primary", "rename")
        line.addWidget(self.offline)
        line.addWidget(self.model)
        box.addLayout(line)
        self.count()
        return card

    def count(self):
        value = self.text.toPlainText()
        ok = bool(value.strip()) and len(value) <= 12000
        self.model.setEnabled(ok)
        self.offline.setEnabled(ok)
        self.info.setText(f"{len(value)} / 12000 字   ·   默认离线，AI 请求发送前会再次展示资料")
        self.example.setEnabled(not value.strip())

    def insert_sample(self):
        if not self.text.toPlainText().strip():
            self.text.setPlainText(SAMPLE)

    def local(self):
        try:
            self.present(local_notes(self.text.toPlainText()))
        except ValueError as exc:
            QMessageBox.warning(self, "请检查文字", str(exc))

    def request(self):
        raw = self.text.toPlainText()
        try:
            view = numbered_text(raw)
        except ValueError as exc:
            QMessageBox.warning(self, "请检查文字", str(exc))
            return
        request = ModelRequest(
            self,
            self.config,
            "AI 整理需求",
            "发送下列原话、行号和通用木作字段说明。已有表单和图纸不会附带发送。请先核对是否含有客户资料。",
            view,
        )
        if request.exec() == QDialog.Accepted:
            self.config = request.config
            self.job.start(partial(request_notes, consent=True), self.config, raw)
        request.deleteLater()

    def candidates(self):
        card = QWidget()
        box = layout(card, vertical=True, gap=8)
        self.notice = label("", "note", wrap=True)
        box.addWidget(self.notice)
        self.table = QTableWidget(0, 6)
        t = self.table
        t.setHorizontalHeaderLabels(["采用", "分组", "字段", "建议值", "核对提示", "原话"])
        t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        t.horizontalHeader().setStretchLastSection(True)
        for col, width in enumerate((46, 115, 101, 124, 151, 260)):
            t.setColumnWidth(col, width)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setDefaultSectionSize(32)
        t.verticalHeader().hide()
        t.itemChanged.connect(self.refresh)
        t.currentCellChanged.connect(self.source)
        box.addWidget(t, 1)
        self.quote = QPlainTextEdit()
        self.quote.setReadOnly(True)
        self.quote.setAccessibleName("所选字段的原话")
        self.quote.setFixedHeight(75)
        box.addWidget(self.quote)
        self.counts = label("", "detail", wrap=True)
        box.addWidget(self.counts)
        line = layout(gap=6)
        line.addWidget(button("修改原话", self.back, "flat", "back"))
        self.gaps = button("查看遗漏", self.show_gaps, "flat")
        line.addWidget(self.gaps)
        line.addWidget(button("勾选无提示项", lambda: self.select(True), "flat"))
        line.addWidget(button("清空勾选", lambda: self.select(False), "flat"))
        line.addStretch()
        self.fresh = button("另建草稿", self.create_new, "flat")
        self.fresh.setVisible(self.existing is not None)
        line.addWidget(self.fresh)
        self.apply = button(
            "对照当前需求" if self.existing is not None else "带入新草稿", self.accept, "primary", "ok"
        )
        line.addWidget(self.apply)
        box.addLayout(line)
        return card

    def show_gaps(self):
        if not self.notes or not self.notes.unparsed:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("逐条核对遗漏")
        dialog.resize(min(730, self.width()), min(480, self.height()))
        box = layout(dialog, vertical=True, margin=16, gap=10)
        box.addWidget(
            label(
                "以下内容可能没有带入草稿。请对照完整原话，必要时返回修改或在需求书里补填。",
                "note",
                wrap=True,
            )
        )
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText("\n\n".join(self.notes.unparsed))
        box.addWidget(details, 1)
        box.addWidget(button("回到核对", dialog.accept, "primary"))
        dialog.exec()
        dialog.deleteLater()

    def source(self, *_):
        i = self.table.currentRow()
        if not self.loading and self.notes and i >= 0:
            fact = self.notes.facts[i]
            self.quote.setPlainText(f"第 {fact.line} 行    {fact.quote}")

    def back(self):
        self.stack.setCurrentIndex(0)
        self.phase.setText("1   粘贴沟通记录")

    def present(self, notes):
        if not notes.facts:
            QMessageBox.information(
                self,
                "没有可带入的字段",
                "未找到能和原话对应的有效字段。请补充字段名及数值，或按示例格式使用离线提取。已有需求未改变。",
            )
            return
        self.notes = notes
        self.loading = True
        t = self.table
        t.setUpdatesEnabled(False)
        t.setRowCount(len(notes.facts))
        for i, fact in enumerate(notes.facts):
            for j, value in enumerate(
                ("", fact.label, fact.title, str(fact.value), fact.caution or fact.source, fact.quote)
            ):
                cell = QTableWidgetItem(value)
                flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
                if not j:
                    flags |= Qt.ItemIsUserCheckable
                    checked = fact.source == "离线" and not fact.caution
                    cell.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                cell.setFlags(flags)
                cell.setToolTip(value)
                if fact.caution:
                    cell.setBackground(QColor("#FCF1D8"))
                t.setItem(i, j, cell)
        t.setCurrentCell(0, 1)
        t.setUpdatesEnabled(True)
        self.loading = False
        self.notice.setText(
            f"尺寸已换算成毫米。未通过原文或格式检查 {notes.rejected} 项，未识别片段 {len(notes.unparsed)} 处。请核对行号、分组和尺寸，特别留意遗漏。"
        )
        self.gaps.setVisible(bool(notes.unparsed))
        self.gaps.setText(f"查看遗漏 ({len(notes.unparsed)})")
        self.notice.setToolTip("\n".join(v[:100] for v in notes.unparsed[:12]))
        self.phase.setText("2   核对字段")
        self.stack.setCurrentIndex(1)
        self.source()
        self.refresh()

    def select(self, yes):
        self.loading = True
        for i, fact in enumerate(self.notes.facts):
            self.table.item(i, 0).setCheckState(Qt.Checked if yes and not fact.caution else Qt.Unchecked)
        self.loading = False
        self.refresh()

    def refresh(self, *_):
        if self.loading or not self.notes:
            return
        chosen = {i for i in range(len(self.notes.facts)) if self.table.item(i, 0).checkState() == Qt.Checked}
        try:
            self.payload = self.notes.draft(chosen)
            problems = read(self.payload).issues
        except ValueError as exc:
            self.counts.setText(str(exc))
            self.fresh.setEnabled(False)
            self.apply.setEnabled(False)
            self.payload = None
            return
        text = f"已勾选 {len(chosen)} / {len(self.notes.facts)} 项"
        missing = self.notes.omissions(self.payload)
        if self.existing is not None:
            from drawing.millwork.amendments import propose_changes

            try:
                proposal = propose_changes(self.existing, self.payload)
                text += f"   ·   对照当前表单有 {len(proposal.changes)} 项变化，下一步选择要合并的字段。"
            except ValueError as exc:
                text += "   ·   " + str(exc)
            problems = []
        elif missing:
            text += f"   ·   有 {len(missing)} 个编号未带入，包括{missing[0]}。请核对范围。"
        elif problems:
            text += f"   ·   还有 {len(problems)} 项待处理。{problems[0].message}"
        else:
            text += "   ·   已填全必填项，下一步检查定位和结构。"
        self.counts.setText(text)
        details = [*missing, *(p.message for p in problems[:20])]
        self.counts.setToolTip("\n".join(details[:20]) if details else text)
        self.fresh.setEnabled(bool(chosen))
        self.apply.setEnabled(bool(chosen))

    def confirm_scope(self, payload):
        missing = self.notes.omissions(payload)
        if not missing:
            return True
        preview = "\n".join(missing[:8])
        more = f"\n另有 {len(missing) - 8} 个编号" if len(missing) > 8 else ""
        return (
            QMessageBox.question(
                self,
                "请确认木作范围",
                f"沟通记录里有 {len(missing)} 个编号未带入需求。\n\n{preview}{more}\n\n"
                "可能有尺寸待定、提取遗漏或未勾选的内容。选“否”返回核对，选“是”仅保留当前范围。\n"
                "确定排除这些编号吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def create_new(self):
        if (
            self.stack.currentIndex() == 1
            and self.apply.isEnabled()
            and self.payload
            and self.confirm_scope(self.payload)
        ):
            super().accept()

    def accept(self):
        if self.stack.currentIndex() != 1 or not self.apply.isEnabled() or not self.payload:
            return
        if self.existing is not None:
            from drawing.millwork.amendments import propose_changes

            from .wood_changes import ChangesDialog

            try:
                proposal = propose_changes(self.existing, self.payload)
            except ValueError as exc:
                QMessageBox.warning(self, "请核对编号", str(exc))
                return
            if not proposal.changes:
                QMessageBox.information(self, "需求相同", "已选字段与当前需求一致，不需要合并。")
                return
            compare = ChangesDialog(self, proposal)
            approved = compare.exec() == QDialog.Accepted
            compare.deleteLater()
            if not approved:
                return
            if not self.confirm_scope(compare.payload):
                return
            self.payload = compare.payload
            self.merged = True
        elif not self.confirm_scope(self.payload):
            return
        super().accept()
