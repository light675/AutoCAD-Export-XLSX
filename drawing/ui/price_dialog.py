# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""核价对话框。在独立副本内完成分组、单位、数量、单价与费用的核对。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QTabWidget,
    QWidget,
)

from desktop_style import Choice, button, field, frame, label, layout
from drawing.offers.reader import verify_snapshot
from drawing.offers.save_pricing import save_pricing
from drawing.quote_template import RATES
from drawing.revisions.frames import comparisons, from_pricing
from quote_data import UNITS

from .frame_review import FrameDialog
from .price_model import FEES, FILTERS, GROUPS, LINES, PriceDelegate, PriceModel

HINTS = {
    LINES: "双击输入格可改，双击“组”可选版本。手填行价优先，换单位后请核价。尺寸为 mm。",
    RATES: "双击“待填”可定价，0 表示免费，“—”表示暂无关联明细。批量补价只填被引用的空格。",
    GROUPS: "同一对照号只能选一组计入。蓝色列控制仍与组关联的明细，原先手动处理的行保留原选择。",
    FEES: "安装费按计入的板件面积计算。运输与补项可改数量和单价。单价留空时不收取。",
}


class PricingDialog(QDialog):
    def __init__(self, parent, editor):
        super().__init__(parent)
        self.editor = editor
        self.saved = None
        self.ready = False
        self.setWindowTitle("核价与复核  ·  图纸出表")
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint)
        self.setObjectName("pricing")
        self.setStyleSheet("""
          QDialog#pricing{background:#F1F5F4}
          QTabWidget::pane{border:1px solid #D5E3E0; background:white;border-radius:6px}
          QTabBar::tab{color:#455C57;background:#E0EAE7; padding:7px 17px; border:0; margin-right:3px;
            border-top-left-radius:6px;border-top-right-radius:6px;}
          QTabBar::tab:selected{color:white;background:#147C69;font-weight:600}
          QPlainTextEdit#evidence{border:0;background:#F7FAF9;color:#284D47;padding:3px 7px;}
        """)
        self.views = {}
        self.models = {}
        self.outer = layout(self, vertical=True, margin=16, gap=9)
        self.build_header()
        self.tabs = QTabWidget()
        self.outer.addWidget(self.tabs, 1)
        for section in (LINES, RATES, GROUPS, FEES):
            model = PriceModel(editor, section, self)
            if model.visible:
                self.add_tab(section, model)
        self.evidence = QPlainTextEdit()
        self.evidence.setObjectName("evidence")
        self.evidence.setReadOnly(True)
        self.evidence.setFixedHeight(57)
        self.outer.addWidget(self.evidence)
        self.tabs.currentChanged.connect(self.show_note)
        self.build_footer()
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)
        QShortcut(QKeySequence.Undo, self, activated=self.undo)
        QShortcut(QKeySequence.Redo, self, activated=self.redo)
        self.refresh()
        if (
            RATES in self.models
            and editor.calc.errors
            and any(editor.price(r) == "" and r in editor.links for r in editor.calc.errors)
        ):
            self.tabs.setCurrentIndex(list(self.models).index(RATES))
        screen = self.screen().availableGeometry()
        self.resize(min(1170, max(720, screen.width() - 76)), min(730, max(435, screen.height() - 90)))

    def build_header(self):
        row = layout(gap=8)
        row.addWidget(label("核价与复核", "heading"))
        self.stats = label("", "detail", wrap=True)
        row.addWidget(self.stats, 1)
        self.compare = button("图框对照", self.open_frames, "flat", "compare")
        self.compare.setVisible(
            any(
                "冲突" in self.editor.evidence(r, 17) or not self.editor.evidence(r, 3)
                for r in self.editor.ledger
            )
        )
        row.addWidget(self.compare)
        self.back = button("撤销", self.undo, "flat")
        self.forward = button("重做", self.redo, "flat")
        self.back.setToolTip("Ctrl+Z")
        self.forward.setToolTip("Ctrl+Y")
        row.addWidget(self.back)
        row.addWidget(self.forward)
        self.outer.addLayout(row)
        bar = frame()
        status = layout(bar, margin=(12, 7, 12, 7), gap=6)
        self.total = label("", "lead")
        self.feedback = label("", "small", wrap=True)
        status.addWidget(self.total)
        status.addWidget(self.feedback, 1)
        self.error_button = button("定位问题", self.jump_error, "flat")
        status.addWidget(self.error_button)
        self.outer.addWidget(bar)

    def add_tab(self, section, model):
        body = QWidget()
        inner = layout(body, margin=(9, 7, 9, 7), vertical=True, gap=6)
        inner.addWidget(label(HINTS[section], "small", wrap=True))
        self.models[section] = model
        if section == LINES:
            self.line_controls(inner)
        elif section == RATES:
            self.batch_controls(inner)
        view = QTableView()
        self.views[section] = view
        view.setModel(model)
        view.setItemDelegate(PriceDelegate(view))
        view.setAlternatingRowColors(True)
        view.setSelectionMode(QAbstractItemView.SingleSelection)
        view.setSelectionBehavior(QAbstractItemView.SelectItems)
        view.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        view.verticalHeader().hide()
        view.verticalHeader().setDefaultSectionSize(35)
        view.horizontalHeader().setMinimumSectionSize(38)
        view.horizontalHeader().setStretchLastSection(True)
        view.setWordWrap(False)
        for c, (_, width, _) in enumerate(model.columns):
            view.setColumnWidth(c, width)
        view.setCurrentIndex(model.index(0, 0))
        model.changed.connect(self.schedule_refresh)
        model.warning.connect(self.invalid)
        view.selectionModel().currentChanged.connect(self.show_note)
        view.doubleClicked.connect(self.follow_group)
        inner.addWidget(view, 1)
        self.tabs.addTab(body, section)

    def line_controls(self, inner):
        row = layout(gap=8)
        self.filter = Choice()
        self.filter.addItems(FILTERS)
        self.filter.currentIndexChanged.connect(self.refresh_lines)
        self.search = field("查找编号、名称、组号、图框或备注")
        self.search.textChanged.connect(self.refresh_lines)
        self.visible = label("", "small")
        row.addWidget(self.filter)
        row.addWidget(self.search, 1)
        row.addWidget(self.visible)
        inner.addLayout(row)

    def batch_controls(self, inner):
        row = layout(gap=6)
        self.unit = Choice()
        self.unit.addItems(UNITS)
        active = [u for u in UNITS if any(self.editor.usage[r, u] for r in self.editor.catalog)]
        if active:
            self.unit.setCurrentText(active[0])
        self.price = field("统一单价（元）", 18)
        self.price.setMaximumWidth(175)
        row.addWidget(label("批量填空", "field"))
        row.addWidget(self.unit)
        row.addWidget(self.price)
        row.addWidget(button("补齐空价", self.batch, "", "sheet"))
        self.batch_hint = label("", "small", wrap=True)
        row.addWidget(self.batch_hint, 1)
        inner.addLayout(row)

    def build_footer(self):
        row = layout(gap=8)
        self.dirty = label("", "small", wrap=True)
        row.addWidget(self.dirty, 1)
        row.addWidget(button("关闭", self.reject, "flat"))
        self.partial = button("另存进度", lambda: self.save(False), "", "sheet")
        self.next_step = button("预览客户单", lambda: self.save(True), "primary")
        row.addWidget(self.partial)
        row.addWidget(self.next_step)
        self.outer.addLayout(row)

    def schedule_refresh(self):
        # 在编辑器关闭后再更新筛选，避免当前格在提交过程中消失。
        QTimer.singleShot(0, self.refresh)

    def refresh_lines(self, *_):
        if LINES not in self.views:
            return
        model = self.models[LINES]
        model.refresh(self.filter.currentText(), self.search.text())
        self.visible.setText(f"{len(model.visible)} 行")
        view = self.views[LINES]
        if not view.currentIndex().isValid() and model.visible:
            view.setCurrentIndex(model.index(0, 0))
        self.show_note()

    def refresh(self):
        s = self.editor
        self.refresh_lines()
        for section, model in self.models.items():
            if section != LINES:
                model.refresh()
        counts = s.calc.counts
        self.stats.setText(f"计入 {counts['计入']}    待核 {counts['待核']}    排除 {counts['排除']}")
        self.back.setEnabled(bool(s.history))
        self.forward.setEnabled(bool(s.future))
        self.dirty.setText(f"已改 {len(s.edits)} 格，另存新副本" if s.edits else "原表保持不变")
        self.partial.setEnabled(bool(s.edits))
        self.error_button.setVisible(bool(s.calc.errors))
        try:
            snapshot = s.preview()
        except ValueError as err:
            self.total.setText(f"待修正 {len(s.calc.errors)} 项" if s.calc.errors else "尚未完成")
            error = next(iter(s.calc.errors.values()), str(err))
            self.feedback.setText(error[:130])
            self.next_step.setEnabled(False)
        else:
            self.total.setText(f"合计 ¥{snapshot.offer.total:,.2f}")
            zero = sum(item.amount == 0 for item in snapshot.offer.items)
            message = f"含费用 {snapshot.offer.fees} 项。待核和排除行不进入客户单。"
            self.feedback.setText(message + (f" 请确认 {zero} 项零金额。" if zero else ""))
            self.next_step.setEnabled(True)
        self.next_step.setText("另存并预览客户单" if s.edits else "预览客户单")
        self.show_note()

    def show_note(self, *_):
        if not hasattr(self, "evidence"):
            return
        section = list(self.models)[self.tabs.currentIndex()]
        current = self.views[section].currentIndex()
        model = self.models[section]
        note = model.note(*model.location(current)) if current.isValid() else "没有匹配的行。"
        self.evidence.setPlainText(note)

    def focus_cell(self, section, row, column):
        model = self.models[section]
        if row not in model.visible:
            return
        self.tabs.setCurrentIndex(list(self.models).index(section))
        view = self.views[section]
        index = model.index(model.visible.index(row), column)
        view.setCurrentIndex(index)
        view.scrollTo(index, QAbstractItemView.PositionAtCenter)
        view.setFocus()

    def follow_group(self, index):
        model = index.model()
        row, key = model.location(index)
        if model.section == LINES and row in self.editor.groups and key in ("group", 12):
            self.focus_cell(GROUPS, self.editor.groups[row], 2)
        elif model.section == GROUPS and key in (0, 1, 6):
            first = next((r for r, g in self.editor.groups.items() if g == row), None)
            if first is not None:
                self.filter.setCurrentIndex(0)
                self.search.setText(model.value(row, 0))
                self.focus_cell(LINES, first, 2)

    def open_frames(self):
        pairs = list(comparisons(from_pricing(self.editor)))
        if not pairs:
            QMessageBox.information(
                self, "图框对照", "本次没有同日同号冲突图框，也没有整框明细相同的无编号图框。"
            )
            return
        section = list(self.models)[self.tabs.currentIndex()]
        current = self.views[section].currentIndex()
        selected = None
        if current.isValid() and section in (GROUPS, LINES):
            at, _ = self.models[section].location(current)
            selected = (
                at if section == LINES else next((r for r, g in self.editor.groups.items() if g == at), None)
            )
        dialog = FrameDialog(self, pairs, selected)
        try:
            if dialog.exec() != QDialog.Accepted or dialog.target is None:
                return
            row = dialog.target
            if row in self.editor.groups:
                self.focus_cell(GROUPS, self.editor.groups[row], 2)
            else:
                self.filter.setCurrentIndex(0)
                self.search.clear()
                self.focus_cell(LINES, row, 2)
        finally:
            dialog.deleteLater()

    def jump_error(self):
        s = self.editor
        if not s.calc.errors:
            return
        r = next(iter(s.calc.errors))
        if r in s.data.fees:
            self.focus_cell(FEES, r, 1 if s.data.printed.cell(r, 9) else 3)
            return
        unit = s.data.printed.cell(r, 8)
        if (
            r in s.links
            and unit in UNITS
            and not s.price(r)
            and (r, 9) in s.data.printed.formulas
            and RATES in self.models
        ):
            self.focus_cell(RATES, s.links[r], UNITS.index(unit) + 1)
            return
        self.search.clear()
        self.filter.setCurrentIndex(1)
        self.focus_cell(LINES, r, 5 if not s.price(r) else 2)

    def invalid(self, message):
        self.evidence.setPlainText("本次修改未生效    " + message)
        self.feedback.setText(message)

    def batch(self):
        try:
            n = self.editor.fill_missing(self.unit.currentText(), self.price.text())
        except ValueError as exc:
            self.batch_hint.setText(str(exc))
            return
        self.batch_hint.setText(f"已补 {n} 个分类价" if n else "该单位没有被引用的空价。")
        self.refresh()

    def undo(self):
        self.editor.undo()
        self.refresh()

    def redo(self):
        self.editor.redo()
        self.refresh()

    def save(self, ready):
        if ready:
            try:
                self.editor.preview()
            except ValueError as exc:
                self.invalid(str(exc)[:130])
                return
        source = self.editor.data.path
        target = None
        if self.editor.edits:
            name = "内部报价_已核价.xlsx" if ready else "内部报价_核价进度.xlsx"
            path, _ = QFileDialog.getSaveFileName(
                self,
                "另存内部报价副本",
                str(source.with_name(name)),
                "报价工作簿 (*.xlsx)",
                options=QFileDialog.DontConfirmOverwrite,
            )
            if not path:
                return
            target = Path(path).with_suffix(".xlsx")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            verify_snapshot(self.editor.data)
            self.saved = save_pricing(self.editor, target) if target else source
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "未能另存", str(exc)[:500])
            return
        QApplication.restoreOverrideCursor()
        self.ready = ready
        self.accept()

    def reject(self):
        if (
            self.editor.edits
            and QMessageBox.question(
                self,
                "放弃本次修改？",
                "有尚未另存的核价内容。放弃修改并关闭？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        super().reject()
