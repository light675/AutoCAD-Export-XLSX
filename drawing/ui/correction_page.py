# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""DXF 校订工作台。只在用户确认后对副本应用可见建议。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHeaderView,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from desktop_style import Choice, button, field, frame, label, layout
from drawing.correction.books import load_names, names_book
from drawing.correction.patches import apply_to_entity, compile_plan
from drawing.correction.plan import LABEL, NAME, NAMING, SPELL, STYLE, create, display, safe_name
from drawing.correction.write import store_copy
from drawing.naming.provider import Config
from drawing.ui.tasks import ReaderJob


class Job(QThread):
    message = Signal(str)

    def __init__(self, parent, fn, args, progress):
        super().__init__(parent)
        self.fn = fn
        self.args = args
        self.with_progress = progress
        self.value = None
        self.failure = ""

    def run(self):
        try:
            options = {"progress": self.message.emit} if self.with_progress else {}
            self.value = self.fn(*self.args, **options)
        except Exception as exc:
            self.failure = str(exc)[:800] or type(exc).__name__


class CorrectionPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.setAcceptDrops(True)
        self.owner = owner
        self.config = Config.environment()
        self.local_mode = self.local_folder = None
        self.remote = ReaderJob(self, "正在获取模型名称建议…")
        self.remote.completed.connect(self.apply_ai)
        self.result = None
        self.job = None
        self.plan = None
        self.dirty = False
        self.active = False
        self.edited = {}
        self.selected = set()
        self.setObjectName("page")
        self.main = layout(self, vertical=True, margin=(22, 16, 22, 16), gap=12)
        self.topbar()
        self.inputs()
        self.results()
        self.buttons()
        self.reset()

    def topbar(self):
        line = layout()
        line.addWidget(label("DXF 校订", "heading"))
        line.addWidget(label("仅生成副本", "tag"))
        line.addStretch()
        self.summary_label = label("原件只读  ·  不调用 CAD", "note")
        line.addWidget(self.summary_label)
        line.addWidget(button("操作说明", self.help, "flat", "help"))
        self.main.addLayout(line)
        self.tip = label(
            "只处理选定的文字与标签。保存时逐段比较原件和副本，复核编号、尺寸、数量和排布。",
            "note",
            wrap=True,
        )
        self.main.addWidget(self.tip)

    def inputs(self):
        panel = frame()
        self.main.addWidget(panel)
        self.inputbox = layout(panel, vertical=True, margin=(14, 12, 14, 12), gap=8)
        self.source = field("拖放 UTF-8 文本 DXF，支持 AutoCAD 2007 及以上", 2048)
        self.reference = field("可选 · 已命名的 CSV 或 XLSX，用作参考", 2048)
        self.read = button("分析原图", self.analyze, "primary", "search")
        for title, edit, ref in (("原始图纸", self.source, False), ("参考明细", self.reference, True)):
            edit.setReadOnly(True)
            edit.setClearButtonEnabled(False)
            edit.setAccessibleName(title)
            line = layout()
            line.addWidget(label(title, "field"))
            line.addWidget(edit, 1)
            line.addWidget(button("选择", lambda checked=False, r=ref: self.choose(r), "flat", "folder"))
            if ref:
                line.addWidget(button("清除", lambda: self.assign("", True), "bare"))
            else:
                line.addWidget(self.read)
            self.inputbox.addLayout(line)

    def results(self):
        panel = frame()
        self.main.addWidget(panel, 1)
        self.card = layout(panel, vertical=True, margin=(14, 12, 14, 12), gap=9)
        row = layout(gap=7)
        self.scope = Choice()
        self.scope.addItems(["全部改动", STYLE, SPELL, NAME, LABEL, "已勾选", "尚未填写"])
        self.scope.currentIndexChanged.connect(self.filter)
        row.addWidget(self.scope)
        self.search = field("按句柄、文字或图层搜索…")
        self.search.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.search.textChanged.connect(self.filter)
        row.addWidget(self.search, 1)
        self.styles = button("勾选可见乘号", self.choose_styles, "flat", "ok")
        row.addWidget(self.styles)
        self.symbol = Choice()
        self.symbol.addItems(["乘号 ×", "字母 x"])
        self.symbol.currentIndexChanged.connect(self.change_symbol)
        self.symbol.setToolTip("图纸字体不支持乘号时可选择 ASCII 字母 x。")
        row.addWidget(self.symbol)
        self.clear = button("取消勾选", self.clear_checked, "bare")
        row.addWidget(self.clear)
        self.card.addLayout(row)
        self.table = QTableWidget(0, 7)
        table = self.table
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setHorizontalHeaderLabels(
            ["采纳", "校订类型", "对象句柄", "建议值 · 可补名", "图层", "图上位置", "原始标注"]
        )
        table.horizontalHeader().setDefaultAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        table.verticalHeader().hide()
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setAlternatingRowColors(True)
        table.setMinimumHeight(56)
        self.layout_size = ""
        table.horizontalHeader().setStretchLastSection(True)
        table.verticalHeader().setDefaultSectionSize(34)
        table.itemChanged.connect(self.changed)
        table.currentCellChanged.connect(self.explain)
        self.card.addWidget(table, 1)
        self.blank = QWidget()
        middle = layout(self.blank, vertical=True, gap=9)
        middle.addStretch()
        self.blank_title = label("选择一份图纸开始", "h2")
        self.blank_title.setAlignment(Qt.AlignCenter)
        middle.addWidget(self.blank_title)
        self.blank_info = label("可校对板件分隔符、疑似错字、缺失名称和无标注的加工矩形。", "note", wrap=True)
        self.blank_info.setAlignment(Qt.AlignCenter)
        middle.addWidget(self.blank_info)
        middle.addWidget(button("选择原图", lambda: self.choose(False), "flat", "folder"), 0, Qt.AlignCenter)
        middle.addStretch()
        self.card.addWidget(self.blank, 1)
        self.reason = label("", "detail", wrap=True)
        self.card.addWidget(self.reason)
        self.compare = QWidget()
        pair = layout(self.compare)
        self.before = QPlainTextEdit()
        self.after = QPlainTextEdit()
        for title, edit in (("原始内容", self.before), ("选中行预览", self.after)):
            box = layout(vertical=True, gap=5)
            box.addWidget(label(title, "field"))
            edit.setAccessibleName(title)
            edit.setReadOnly(True)
            edit.setFixedHeight(108)
            box.addWidget(edit)
            pair.addLayout(box, 1)
        self.card.addWidget(self.compare)

    def buttons(self):
        foot = layout(gap=8)
        self.status = label("", "note", wrap=True)
        self.status.setMinimumWidth(90)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        foot.addWidget(self.status, 1)
        self.ai = button("AI 补名", self.ask_ai, "flat", "rename")
        self.exchange_out = button("导出补名表", self.export_names, "flat", "sheet")
        self.exchange_in = button("导回名称", self.import_names, "flat", "folder")
        self.saved = button("结果目录", self.open_folder, "bare")
        self.save = button("保存校订副本", self.save_as, "primary", "ok")
        for control in (self.ai, self.exchange_out, self.exchange_in, self.saved, self.save):
            foot.addWidget(control)
        self.main.addLayout(foot)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.height() < 720 or self.width() < 920
        if hasattr(self, "after"):
            self.main.setContentsMargins(*((10, 9, 10, 9) if compact else (22, 16, 22, 16)))
            self.main.setSpacing(6 if compact else 12)
            self.inputbox.setContentsMargins(*((9, 7, 9, 7) if compact else (14, 12, 14, 12)))
            self.card.setContentsMargins(*((9, 7, 9, 7) if compact else (14, 12, 14, 12)))
            self.card.setSpacing(5 if compact else 9)
            self.tip.setVisible(not compact)
            self.summary_label.setVisible(self.width() > 810)
            self.reason.setVisible(bool(self.plan and self.plan.edits) and self.height() >= 520)
            self.reason.setToolTip(self.reason.text())
            self.table.setMinimumHeight(42 if self.height() < 540 else 96)
            size = "wide" if self.width() > 1160 else "medium" if self.width() >= 880 else "small"
            if self.layout_size != size:
                widths = {
                    "wide": (56, 106, 104, 162, 130, 182, 274),
                    "medium": (52, 92, 92, 138, 97, 124, 206),
                    "small": (48, 85, 82, 125, 90, 108, 192),
                }
                self.layout_size = size
                for i, width in enumerate(widths[size]):
                    self.table.setColumnWidth(i, width)
            if self.plan and not self.job:
                self.refresh()
            self.search.setMinimumWidth(58)
            self.status.setMinimumWidth(18 if compact else 90)
            self.before.setFixedHeight(46 if self.height() < 580 else 64 if compact else 108)
            self.after.setFixedHeight(46 if self.height() < 580 else 64 if compact else 108)

    def help(self):
        QMessageBox.information(
            self,
            "DXF 校订",
            "1    选择文本 DXF，可选历史明细表，再分析。会跳过布局、共享块内部、隐藏图层和异常对象。\n\n"
            "2    逐行查看原文和预览。可统一勾选乘号，错字须按上下文判断。双击名称单元格可填写名称。\n\n"
            "3    点击 AI 补名，查看待发字段，自选本地或远程模型。也可通过补名表交给同事并导回。检查建议再逐项勾选。\n\n"
            "4    每次生成新的结果目录，含 DXF 副本、校订清单与核验记录。新增轮廓标签位于不打印图层。\n\n"
            "本工具不调整板件尺寸、数量或几何。另存后请在 CAD 中打开副本核对字形、排版与遮挡。",
        )

    def choose(self, ref):
        value, _ = QFileDialog.getOpenFileName(
            self,
            "选择参考表" if ref else "选择源图纸",
            "",
            "明细表 (*.csv *.xlsx)" if ref else "文本图纸 (*.dxf)",
        )
        if value:
            self.assign(value, ref)

    def can_reset(self):
        if not self.dirty:
            return True
        return (
            QMessageBox.question(
                self,
                "尚有未保存改动",
                "继续将丢弃尚未保存的勾选和名称。继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def assign(self, path, ref=False):
        control = self.reference if ref else self.source
        if str(path) == control.text():
            return True
        if self.job or not self.can_reset():
            return False
        control.setText(str(path))
        control.setToolTip(str(path))
        control.setCursorPosition(len(str(path)))
        self.reset()
        return True

    def dragEnterEvent(self, event):
        if not self.job and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        values = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        drawings = [v for v in values if v.suffix.casefold() == ".dxf"]
        tables = [v for v in values if v.suffix.casefold() in (".csv", ".xlsx")]
        if self.job or len(drawings) > 1 or len(tables) > 1 or len(drawings) + len(tables) != len(values):
            QMessageBox.information(self, "拖放文件", "一次可拖放一份 DXF 和一份参考明细。")
            return
        if drawings and not self.assign(drawings[0]):
            return
        if tables:
            self.assign(tables[0], True)
        event.acceptProposedAction()

    def reset(self):
        self.selected.clear()
        self.edited = {}
        self.ai_notes = {}
        self.plan = None
        self.dirty = False
        self.result = None
        self.active = True
        self.table.setRowCount(0)
        self.active = False
        self.search.clear()
        self.scope.setCurrentIndex(0)
        self.read.setEnabled(bool(self.source.text()))
        self.status.setText("勾选确认后另存，不覆盖同名文件。")
        self.blank_title.setText("点击分析原图" if self.source.text() else "选择一份图纸开始")
        self.blank_info.setText("可校对板件分隔符、疑似错字、缺失名称和无标注的加工矩形。")
        self.summary_label.setText("原件只读  ·  不调用 CAD")
        self.refresh()

    def start(self, fn, args, callback, text, progress=False):
        if self.job:
            return
        self.status.setText(text)
        self.setEnabled(False)
        self.job = Job(self, fn, args, progress)
        self.callback = callback
        self.job.message.connect(self.status.setText)
        self.job.finished.connect(self.finished)
        self.job.start()

    def finished(self):
        job = self.job
        self.job = None
        self.setEnabled(True)
        job.deleteLater()
        if job.failure:
            self.status.setText("本次操作没有完成，原图保持不变。")
            QMessageBox.warning(self, "操作未完成", job.failure)
            return
        self.callback(job.value)

    def analyze(self):
        if self.source.text() and self.can_reset():
            reference = Path(self.reference.text()) if self.reference.text() else None
            self.start(
                create, (Path(self.source.text()), reference), self.loaded, "读取原图并建立文字与几何索引…"
            )

    def loaded(self, plan):
        self.reset()
        self.plan = plan
        self.active = True
        table = self.table
        table.setUpdatesEnabled(False)
        table.setRowCount(len(plan.edits))
        for i, edit in enumerate(plan.edits):
            target = edit.target
            for c, text in enumerate(
                (
                    "",
                    edit.kind,
                    target.handle,
                    edit.proposal,
                    target.layer,
                    edit.location,
                    edit.original.replace(r"\P", " / "),
                )
            ):
                cell = QTableWidgetItem(text)
                flags = Qt.ItemIsSelectable | Qt.ItemIsEnabled
                if c == 0:
                    flags |= Qt.ItemIsUserCheckable
                    cell.setCheckState(Qt.Unchecked)
                if c == 3 and edit.kind in NAMING:
                    flags |= Qt.ItemIsEditable
                    cell.setBackground(QColor("#FFF3D7"))
                    cell.setToolTip("双击编辑名称，仍需勾选采纳。")
                else:
                    cell.setToolTip(text)
                cell.setFlags(flags)
                table.setItem(i, c, cell)
        table.setUpdatesEnabled(True)
        self.active = False
        summary = plan.summary()
        self.summary_label.setText("    ".join(f"{k} {n}" for k, n in summary.items()) or "未找到建议")
        details = "    ".join(f"{k} {n}" for k, n in plan.source.skipped.items())
        self.summary_label.setToolTip(details)
        self.blank_title.setText("未找到适合自动校订的内容")
        self.blank_info.setText(details or "原图没有改动。")
        self.change_symbol()
        self.filter()
        if plan.edits:
            table.setCurrentCell(0, 1)
        self.explain()

    def value(self, i):
        return self.table.item(i, 3).text().strip()

    def change_symbol(self, *_):
        if not self.plan or self.active:
            return
        self.active = True
        for i, edit in enumerate(self.plan.edits):
            if edit.kind == STYLE:
                self.table.item(i, 3).setText("×" if self.symbol.currentIndex() == 0 else "x")
                if i in self.selected:
                    self.dirty = True
        self.active = False
        self.explain()

    def changed(self, cell):
        if self.active or not self.plan:
            return
        i = cell.row()
        edit = self.plan.edits[i]
        self.active = True
        try:
            if cell.column() == 3 and edit.kind in NAMING:
                self.ai_notes.pop(i, None)
                name = self.value(i)
                if name:
                    name = safe_name(name)
                self.edited[i] = name
                self.selected.discard(i)
                self.table.item(i, 0).setCheckState(Qt.Unchecked)
                cell.setText(name)
            elif cell.column() == 0:
                if cell.checkState() == Qt.Checked:
                    if not self.value(i):
                        raise ValueError("请先双击建议值填入名称。")
                    self.selected.add(i)
                else:
                    self.selected.discard(i)
            self.dirty = True
        except ValueError as exc:
            if cell.column() == 3:
                cell.setText(self.edited.get(i, edit.proposal))
            else:
                cell.setCheckState(Qt.Unchecked)
            QMessageBox.information(self, "请核对内容", str(exc))
        finally:
            self.active = False
        self.refresh()
        self.explain()

    def filter(self, *_):
        if self.active or not self.plan:
            return
        query = self.search.text().strip().casefold()
        select = self.scope.currentIndex()
        first = None
        for i, edit in enumerate(self.plan.edits):
            show = (
                not select
                or (1 <= select <= 4 and self.scope.currentText() == edit.kind)
                or (select == 5 and i in self.selected)
                or (select == 6 and not self.value(i))
            )
            if show and query:
                show = (
                    query
                    in " ".join(
                        [edit.original, edit.target.layer, edit.target.handle, self.value(i)]
                    ).casefold()
                )
            self.table.setRowHidden(i, not show)
            if first is None and show:
                first = i
        self.table.setCurrentCell(first if first is not None else -1, 1)
        self.explain()
        self.refresh()

    def refresh(self):
        n = len(self.plan.edits) if self.plan else 0
        self.table.setVisible(n > 0)
        self.compare.setVisible(n > 0)
        self.reason.setVisible(n > 0 and self.height() >= 520)
        self.blank.setVisible(n == 0)
        self.styles.setEnabled(bool(self.plan and self.plan.summary().get(STYLE)))
        self.clear.setEnabled(bool(self.selected))
        self.save.setEnabled(bool(self.selected))
        self.saved.setVisible(self.result is not None)
        for ctrl in (self.ai, self.exchange_in, self.exchange_out):
            ctrl.setEnabled(bool(self.plan and self.plan.names()))
        if self.plan:
            count = sum(not self.table.isRowHidden(i) for i in range(n))
            details = (
                f"显示 {count} / {n}    已选 {len(self.selected)}    参考匹配 {self.plan.evidence['matches']}"
            )
            self.status.setText(details if self.width() > 860 else f"已选 {len(self.selected)} / {n}")
            self.status.setToolTip((details + "\n" + self.summary_label.toolTip()).strip())

    def check_many(self, clear):
        if not self.plan:
            return
        self.active = True
        for i, edit in enumerate(self.plan.edits):
            if clear or not self.table.isRowHidden(i) and edit.kind == STYLE:
                self.table.item(i, 0).setCheckState(Qt.Unchecked if clear else Qt.Checked)
                if clear:
                    self.selected.discard(i)
                else:
                    self.selected.add(i)
        self.active = False
        self.dirty = bool(self.selected or self.edited)
        self.filter()

    def choose_styles(self):
        self.check_many(False)

    def clear_checked(self):
        self.check_many(True)

    def explain(self, *_):
        if self.active or not self.plan:
            return
        i = self.table.currentRow()
        if i < 0 or i >= len(self.plan.edits) or self.table.isRowHidden(i):
            self.reason.setText("没有匹配的候选。")
            self.before.clear()
            self.after.clear()
            return
        edit = self.plan.edits[i]
        current = self.value(i)
        self.reason.setText(
            self.ai_notes.get(i, edit.reason)
            + ("    勾选后生效。" if i not in self.selected else "    已选中。")
        )
        if edit.kind == LABEL:
            self.before.setPlainText(edit.original)
            self.after.setPlainText(
                f"不打印图层    {current or '双击建议值填写名称'}\n旋转 {edit.orientation}°，中心对齐。"
            )
        else:
            self.before.setPlainText(display(edit.target))
            try:
                group = [
                    (r, self.value(j))
                    for j, r in enumerate(self.plan.edits)
                    if r.target.handle == edit.target.handle
                    and (j == i or j in self.selected)
                    and self.value(j)
                ]
                preview = display(edit.target, apply_to_entity(group)) if group else "双击建议值填写名称。"
            except ValueError as exc:
                preview = str(exc)
            self.after.setPlainText(preview)

    @property
    def base(self):
        return self.owner.output if self.owner.output.is_dir() else self.owner.output.parent

    def ask_ai(self):
        """只提交可见、未编辑和未选中的名称行，任何 AI 建议都需要逐项确认。"""
        if not self.plan:
            return
        from drawing.naming.provider import request_prepared
        from drawing.ui.name_dialog import ProviderDialog

        candidates = [
            edit.item
            for i, edit in enumerate(self.plan.edits)
            if edit.item is not None
            and i not in self.edited
            and i not in self.selected
            and not self.table.isRowHidden(i)
            and edit.kind in NAMING
        ]
        if not candidates:
            QMessageBox.information(self, "没有待补行", "当前筛选下没有未勾选且未手动编辑的补名项。")
            return
        dialog = ProviderDialog(
            self, candidates, self.config, folder=self.local_folder, offline=self.local_mode
        )
        accepted = dialog.exec() == QDialog.Accepted
        self.local_folder = dialog.files.folder
        self.local_mode = dialog.local_inference
        dialog.deleteLater()
        if not accepted:
            return
        if self.local_mode:
            from drawing.naming.offline import infer
            from drawing.ui.local_files import Operation

            suggestions = Operation(self, "本机 AI 辅助补名", infer, self.local_folder, dialog.selected).run()
            if suggestions is not None:
                self.apply_ai(suggestions)
        else:
            self.config = dialog.config
            self.remote.start(request_prepared, self.config, dialog.selected)

    def apply_ai(self, suggestions):
        if not self.plan:
            return
        self.active = True
        received = 0
        try:
            for i, edit in enumerate(self.plan.edits):
                if not edit.item or edit.kind not in NAMING or i in self.edited or i in self.selected:
                    continue
                item = suggestions.get(edit.item.key)
                if not item:
                    continue
                try:
                    name = safe_name(item.name)
                except ValueError:
                    continue
                self.table.item(i, 3).setText(name)
                self.table.item(i, 3).setToolTip("AI 候选    " + item.reason)
                self.edited[i] = name
                self.ai_notes[i] = f"AI 候选    {item.reason}"
                received += 1
        finally:
            self.active = False
        self.dirty |= bool(received)
        self.filter()
        QMessageBox.information(
            self, "AI 补名", f"收到 {received} 个有效建议。请逐项核对并勾选，本次未写入图纸。"
        )

    def export_names(self):
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "另存名称候选",
            str(self.base / "名称候选.xlsx"),
            "工作簿 (*.xlsx)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if dest:
            self.start(
                names_book,
                (self.plan, Path(dest).with_suffix(".xlsx")),
                self.names_written,
                "正在保存名称候选…",
            )

    def names_written(self, path):
        self.result = path.parent
        self.refresh()
        QMessageBox.information(
            self, "补名表已导出", f"{path}\n\n可用图纸出表软件的智能补名，也可直接填写 C 列，保存后导回。"
        )

    def import_names(self):
        src, _ = QFileDialog.getOpenFileName(self, "选择已补名称的副本", "", "工作簿 (*.xlsx)")
        if src:
            self.start(load_names, (self.plan, Path(src)), self.accept_names, "核对原图指纹与对象…")

    def accept_names(self, changes):
        self.active = True
        for i, edit in enumerate(self.plan.edits):
            if edit.key in changes:
                self.ai_notes.pop(i, None)
                self.edited[i] = changes[edit.key]
                self.table.item(i, 3).setText(changes[edit.key])
                self.table.item(i, 0).setCheckState(Qt.Unchecked)
                self.selected.discard(i)
        self.active = False
        self.dirty = True
        self.scope.setCurrentIndex(0)
        self.search.clear()
        self.filter()
        QMessageBox.information(self, "导回完成", f"已读回 {len(changes)} 个名称。请核对并勾选后再保存。")

    def save_as(self):
        approved = {self.plan.edits[i].key: self.value(i) for i in sorted(self.selected)}
        try:
            compiled = compile_plan(self.plan, approved)
        except ValueError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        message = (
            f"将修改副本中的 {len(compiled.expected)} 个文字对象，并新增 {len(compiled.labels)} 个不打印标签。"
            "已勾选但被筛选隐藏的项目也会保存。原件保持不变。继续吗？"
        )
        if (
            QMessageBox.question(
                self, "另存校订副本", message, QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            != QMessageBox.Yes
        ):
            return
        folder = QFileDialog.getExistingDirectory(self, "选择保存位置，将自动新建结果目录", str(self.base))
        if folder:
            self.start(store_copy, (self.plan, approved, Path(folder)), self.complete, "准备保存…", True)

    def complete(self, path):
        self.result = path.parent
        self.dirty = False
        self.refresh()
        QMessageBox.information(
            self,
            "验证完成",
            f"{path}\n\n原文件未改动。校订清单和核验记录保存在同一目录。请用 CAD 复核显示与遮挡。",
        )

    def open_folder(self):
        if self.result:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.result)))
