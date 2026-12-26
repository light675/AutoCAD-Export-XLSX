# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""客户报价。明确读取用户保存的工作簿，预览精简副本，仅在用户要求时另存。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QWidget,
)

from desktop_results import open_local
from desktop_style import button, field, frame, label, labeled, layout
from drawing.offers.model import Identity
from drawing.offers.pricing import Pricing
from drawing.offers.reader import read_offer, verify_snapshot
from drawing.offers.workbook import export_excel

from .offer_preview import Preview
from .tasks import ReaderJob


def _logo(path):
    from csv_to_quote_xlsx import prepare_logo

    return prepare_logo(path, 144, 60).ref.getvalue()


class OfferPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("page")
        self.reader = ReaderJob(self, "核对已保存的报价、处理状态和费用…")
        self.reader.completed.connect(self.review_loaded)
        self.edit_requested = False
        self.retain_identity = False
        self.source = None
        self.snapshot = None
        self.offer = None
        self.logo_data = b""
        self.project = None
        self.edits = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(420)
        self.timer.timeout.connect(self.rebuild)
        self.outer = layout(self, vertical=True, margin=(18, 16, 18, 14), gap=10)
        self.setup_toolbar()
        self.shelf = QWidget()
        self.outer.addWidget(self.shelf, 1)
        body = layout(self.shelf, gap=10)
        body.addWidget(self.contact_panel())
        self.preview = Preview()
        body.addWidget(self.preview.panel, 1)
        self.setup_placeholder()
        self.setup_actions()
        self.blank()

    def setup_toolbar(self):
        bar = layout(gap=6)
        bar.addWidget(label("客户报价", "heading"))
        self.filename = label("", "small")
        self.filename.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bar.addWidget(self.filename, 1)
        self.original = button("打开原表", lambda: open_local(self, self.source), "flat")
        self.refresh = button("重新读取", self.reload, "flat")
        self.pricing = button("核价与复核", self.reprice, "flat")
        bar.addWidget(self.pricing)
        bar.addWidget(self.original)
        bar.addWidget(self.refresh)
        bar.addWidget(button("选择内部报价", self.choose, "", "folder"))
        self.outer.addLayout(bar)
        self.summary = label("", "tag", wrap=True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.outer.addWidget(self.summary)

    def setup_placeholder(self):
        self.empty = frame()
        placeholder = layout(self.empty, vertical=True, margin=18, gap=14)
        placeholder.addStretch()
        self.welcome = label("选择一份内部工作簿", "h2", wrap=True)
        placeholder.addWidget(self.welcome, 0, Qt.AlignCenter)
        self.instructions = label("", "detail", wrap=True)
        self.instructions.setAlignment(Qt.AlignCenter)
        self.instructions.setMaximumWidth(545)
        placeholder.addWidget(self.instructions, 0, Qt.AlignCenter)
        row = layout()
        row.addStretch()
        row.addWidget(button("使用本次导出", self.current, "", "sheet"))
        row.addWidget(button("打开报价工作簿", self.choose, "primary", "folder"))
        row.addStretch()
        placeholder.addLayout(row)
        placeholder.addWidget(label("仅在本机处理，不会发送给客户。", "note"), 0, Qt.AlignCenter)
        placeholder.addStretch()
        self.outer.addWidget(self.empty, 1)

    def setup_actions(self):
        self.actions = QWidget()
        row = layout(self.actions, gap=7)
        self.confirm = QCheckBox("已核对明细和金额")
        self.confirm.toggled.connect(self.buttons)
        row.addWidget(self.confirm)
        row.addStretch()
        self.xlsx = button("另存 Excel", lambda: self.save("xlsx"), "", "sheet")
        self.pdf = button("另存 PDF", lambda: self.save("pdf"), "primary", "file")
        row.addWidget(self.xlsx)
        row.addWidget(self.pdf)
        self.outer.addWidget(self.actions)

    def contact_panel(self):
        panel = frame()
        interior = layout(panel, vertical=True, margin=5, gap=2)
        self.form = QScrollArea()
        self.form.setWidgetResizable(True)
        self.form.setFrameShape(QScrollArea.NoFrame)
        self.form.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.form.setStyleSheet("QScrollArea, QWidget#offerMeta{background:white;border:0}")
        editor = QWidget()
        editor.setObjectName("offerMeta")
        controls = layout(editor, vertical=True, margin=8, gap=7)
        controls.addWidget(label("对外资料", "lead"))
        for key, title, limit in (
            ("company", "供货方", 120),
            ("contact", "业务联系", 100),
            ("customer", "客户", 100),
            ("project", "项目", 120),
            ("serial", "报价单号", 40),
            ("issued", "报价日期", 24),
        ):
            e = field("选填" if key != "issued" else "如 2026-06-01", limit)
            self.edits[key] = e
            e.textChanged.connect(self.changed)
            controls.addLayout(labeled(title, e))
        self.note = QPlainTextEdit()
        self.note.setAcceptDrops(False)
        self.note.setFixedHeight(87)
        self.note.setPlaceholderText("可见于客户单。限 300 字。")
        self.note.textChanged.connect(self.changed)
        controls.addWidget(label("报价说明", "field"))
        controls.addWidget(self.note)
        logos = layout()
        logos.addWidget(button("选择标志", self.choose_logo, "flat", "logo"))
        self.remove_logo = button("移除", lambda: self.set_logo(""), "bare", "x")
        logos.addWidget(self.remove_logo)
        logos.addStretch()
        controls.addLayout(logos)
        controls.addWidget(
            label("仅带出计入行、已填费用和这里的资料。隐藏行仍按处理列判断。", "small", wrap=True)
        )
        controls.addStretch()
        self.form.setWidget(editor)
        interior.addWidget(self.form)
        self.meta = panel
        panel.setFixedWidth(274)
        return panel

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "meta"):
            return
        small = self.height() < 570 or self.width() < 740
        self.meta.setFixedWidth(215 if small else 274)
        self.outer.setContentsMargins(*((11, 8, 11, 8) if small else (18, 16, 18, 14)))
        self.outer.setSpacing(6 if small else 10)
        self.show_filename()

    def show_filename(self):
        text = self.source.name if self.source else ""
        self.filename.setText(
            QFontMetrics(self.filename.font()).elidedText(
                text, Qt.ElideMiddle, max(10, self.filename.width() - 4)
            )
        )
        self.filename.setToolTip(str(self.source or ""))

    def blank(self):
        self.timer.stop()
        self.snapshot = self.offer = None
        self.confirm.setChecked(False)
        self.shelf.hide()
        self.actions.hide()
        self.summary.hide()
        self.preview.clear()
        self.empty.show()
        self.original.setEnabled(bool(self.source))
        self.refresh.setEnabled(bool(self.source))
        self.pricing.setEnabled(bool(self.source))
        self.show_filename()
        self.welcome.setText("核对报价后生成客户单" if not self.source else "等待有效报价")
        self.instructions.setText(
            "选择工作台导出的报价表，在软件内填写单价、处理待核行和附加费。客户单仅保留已计入的明细、费用和对外资料。"
            if not self.source
            else "点击「核价与复核」补充单价、调整处理方式或继续上次的核价进度。也可在外部编辑原表，保存后重新读取。"
        )

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择已保存的内部报价", str(self.owner.output), "报价工作簿 (*.xlsx)"
        )
        if path:
            self.load_path(path)

    def current(self):
        result = self.owner.results.current
        if not result or not result.counts.get("total"):
            QMessageBox.information(self, "没有本次报价", "请先在工作台导出，或选择已保存的完整报价工作簿。")
            return
        self.load_path(Path(result.folder) / result.workbook, getattr(self.owner.results, "project", None))

    def load_path(self, path, project=None):
        self.project = project
        self.source = Path(path)
        self.blank()
        self.edit_requested = self.retain_identity = False
        self.reader.start(Pricing.open, self.source)

    def reprice(self):
        if not self.source:
            return
        self.edit_requested = True
        self.retain_identity = self.snapshot is not None
        self.reader.start(Pricing.open, self.source)

    def review_loaded(self, editor):
        if not self.edit_requested:
            try:
                snapshot = editor.preview()
            except ValueError:
                pass
            else:
                self.loaded(snapshot)
                return
        from .price_dialog import PricingDialog

        dialog = PricingDialog(self, editor)
        accepted = dialog.exec()
        dialog.deleteLater()
        if not accepted:
            return
        self.source = dialog.saved
        if not dialog.ready:
            self.blank()
            self.welcome.setText("已另存核价进度")
            self.instructions.setText(f"进度保存在 {dialog.saved.name}。点击上方「核价与复核」可继续填写。")
            return
        try:
            snapshot = read_offer(self.source)
        except Exception as exc:
            self.blank()
            QMessageBox.warning(self, "请重新读取", str(exc)[:500])
            return
        self.loaded(snapshot)
        if self.source != editor.data.path:
            QMessageBox.information(
                self, "内部报价已保存", f"已另存新副本，请核对客户单预览。\n{self.source}"
            )

    def reload(self):
        if self.source:
            self.load_path(self.source, self.project)

    def loaded(self, snapshot):
        self.snapshot = None
        self.source = snapshot.path
        self.original.setEnabled(True)
        self.refresh.setEnabled(True)
        self.pricing.setEnabled(True)
        self.empty.hide()
        self.actions.show()
        self.shelf.show()
        self.summary.show()
        self.show_filename()
        if not self.retain_identity:
            identity = snapshot.offer.identity
            for key, edit in self.edits.items():
                edit.setText(getattr(identity, key))
            self.edits["project"].setText(getattr(self.project, "project", ""))
            self.note.clear()
            self.set_logo(getattr(self.project, "logo", ""))
        self.retain_identity = False
        self.form.verticalScrollBar().setValue(0)
        self.snapshot = snapshot
        offer = snapshot.offer
        no_charge = sum(item.amount == 0 for item in offer.items)
        warning = f"    ·    零金额 {no_charge} 项" if no_charge else ""
        self.summary.setText(
            f"合计 ¥{offer.total:,.2f}    ·    产品 {offer.products} 项    费用 {offer.fees} 项    ·    未带出  待核 {snapshot.pending} 行   排除 {snapshot.excluded} 行"
            + warning
        )
        self.confirm.setChecked(False)
        self.rebuild()

    def set_logo(self, path):
        try:
            self.logo_data = _logo(path) if path else b""
        except Exception as exc:
            self.logo_data = b""
            QMessageBox.warning(self, "未能添加公司标志", str(exc))
        self.remove_logo.setVisible(bool(self.logo_data))
        self.changed()

    def choose_logo(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择公司标志", "", "图片 (*.png *.jpg *.jpeg)")
        if path:
            self.set_logo(path)

    def changed(self, *args):
        if self.snapshot is None:
            return
        self.offer = None
        self.confirm.setChecked(False)
        self.confirm.setEnabled(False)
        self.buttons()
        self.timer.start()

    def buttons(self, *args):
        ready = self.offer is not None and self.confirm.isChecked()
        self.xlsx.setEnabled(ready)
        self.pdf.setEnabled(ready and bool(self.preview.payload))

    def rebuild(self):
        if not self.snapshot:
            return
        self.timer.stop()
        self.offer = None
        try:
            identity = Identity(
                **{k: c.text().strip() for k, c in self.edits.items()},
                note=self.note.toPlainText().strip(),
                logo=self.logo_data,
            )
            self.offer = replace(self.snapshot.offer, identity=identity)
            from drawing.offers.pdf import pdf_bytes

            self.preview.set_pdf(pdf_bytes(self.offer))
        except Exception as exc:
            self.preview.clear("预览不可用\n\n" + str(exc)[:300])
        self.confirm.setEnabled(self.offer is not None)
        self.buttons()

    def save(self, kind):
        if not self.snapshot or not self.offer or not self.confirm.isChecked():
            return
        name = self.source.parent / f"客户报价单.{kind}"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "另存为客户报价",
            str(name),
            f"{kind.upper()} (*.{kind})",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if not path:
            return
        target = Path(path).with_suffix("." + kind)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            verify_snapshot(self.snapshot)
            if kind == "pdf":
                from drawing.offers.pdf import save_pdf

                saved = save_pdf(self.preview.payload, target)
            else:
                saved = export_excel(self.offer, target)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            self.confirm.setChecked(False)
            QMessageBox.warning(self, "未能另存", str(exc)[:500])
            return
        QApplication.restoreOverrideCursor()
        QMessageBox.information(self, "客户报价已保存", f"已另存为独立副本，未改动内部报价表。\n{saved}")
