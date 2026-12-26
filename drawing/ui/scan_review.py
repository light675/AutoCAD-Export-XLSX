# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""扫描复核窗。左上原点的定位框与导出明细双向联动，用户逐行确认。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QHeaderView,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QTableView,
)

from desktop_style import Choice, button, frame, label, layout
from drawing.scans.drafts import Session, save_session
from drawing.scans.grid import Area, EmptyArea, reread_area
from drawing.scans.regions import Selection, adopt, matching_header, overlaps, position, recognize_selection
from drawing.scans.review import EDITABLE, Review

from .scan_actions import SelectionDialog
from .scan_canvas import SheetImage
from .scan_grid import GridDialog
from .tasks import ReaderJob

COLS = ("处理", "图框ID", *EDITABLE)
TONES = {"待核": "#905500", "计入": "#00765A", "排除": "#A84B38"}


class ItemModel(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.dirty = False

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(COLS)

    def headerData(self, i, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            if orientation == Qt.Vertical:
                return str(i + 1)
            return "定位号" if i == 1 else COLS[i]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        field = COLS[index.column()]
        text = str(self.rows[index.row()].get(field, ""))
        if role in (Qt.DisplayRole, Qt.EditRole, Qt.ToolTipRole):
            return text
        if role == Qt.ForegroundRole and field == "处理":
            return QColor(TONES[text])
        if role == Qt.BackgroundRole and not text and 2 <= index.column() <= 7:
            return QColor("#FEF2D8")
        if role == Qt.TextAlignmentRole and 4 <= index.column() <= 7:
            return int(Qt.AlignVCenter | Qt.AlignRight)

    def flags(self, index):
        base = super().flags(index)
        return base | Qt.ItemIsEditable if index.column() >= 2 else base

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or not index.isValid() or index.column() == 1:
            return False
        field = COLS[index.column()]
        value = str(value).strip()
        if field == "处理" and value not in TONES:
            return False
        record = self.rows[index.row()]
        if str(record.get(field, "")) == value:
            return True
        record[field] = value
        if field != "处理" and record["处理"] == "计入":
            record["处理"] = "待核"
        self.dirty = True
        self.dataChanged.emit(self.index(index.row(), 0), index)
        return True


class ScanDialog(QDialog):
    def __init__(self, owner, result, project, session=None):
        super().__init__(owner)
        self.setWindowTitle("对照原图 · " + result.filename)
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1180, screen.width() - 30), min(870, screen.height() - 50))
        self.source = result.filename
        self.project = project
        self.folder = Path(result.folder)
        self.review = session.review if session else Review.open(self.folder)
        self.rows = session.rows if session else [{**row, "处理": "待核"} for row in self.review.items]
        self.reader = ReaderJob(self, "正在放大所选行并离线重读…")
        self.reader.completed.connect(self.offer_selection)
        self.grid_reader = ReaderJob(self, "正在识别选中表格…")
        self.grid_reader.completed.connect(self.show_grid)
        outer = layout(self, vertical=True, margin=18, gap=9)
        header = layout(gap=8)
        header.addWidget(label("扫描复核", "heading"))
        self.pages = Choice()
        for n, page in self.review.pages.items():
            self.pages.addItem(f"第 {n} 页 · {page['明细']} 条", n)
        header.addWidget(self.pages)
        header.addStretch()
        self.image = SheetImage()
        self.guide = label("滚轮缩放  ·  拖动平移", "small")
        header.addWidget(self.guide)
        self.crop = button("框选重读", style="flat", glyph="search")
        self.crop.setCheckable(True)
        self.crop.setToolTip("按住鼠标左键框选一行。右键取消。")
        self.crop.toggled.connect(self.toggle_crop)
        self.image.selected.connect(self.selected)
        self.image.cancelled.connect(self.cancel_select)
        header.addWidget(self.crop)
        self.grid_tool = button("框选表格", style="flat", glyph="sheet")
        self.grid_tool.setCheckable(True)
        self.grid_tool.setToolTip("框住表格明细，可一次分列多行。缺少表头时请手工指定列名。")
        self.grid_tool.toggled.connect(self.toggle_grid)
        header.addWidget(self.grid_tool)
        self.fit_page = button("适合窗口", self.image.fit, "flat")
        self.zoom_row = button("放大选区", self.image.detail, "flat", "search")
        header.addWidget(self.fit_page)
        header.addWidget(self.zoom_row)
        self.save_draft = button("保存进度", self.save_progress, "flat", "folder")
        self.save_draft.setToolTip("在扫描复核目录保存一份新进度，可从核查结果继续。")
        header.addWidget(self.save_draft)
        outer.addLayout(header)

        panes = QSplitter(Qt.Vertical)
        panes.addWidget(self.image)
        lower = frame()
        pane = layout(lower, vertical=True, margin=12, gap=8)
        original = layout(gap=9)
        original.addWidget(label("识别原文", "lead"))
        self.anchor = Choice()
        self.anchor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        original.addWidget(self.anchor, 1)
        self.score = label("", "tag")
        original.addWidget(self.score)
        self.add = button("补录一行", self.add_row, "flat", "plus")
        original.addWidget(self.add)
        pane.addLayout(original)
        self.tip = label("", "note", wrap=True)
        pane.addWidget(self.tip)
        self.table = QTableView()
        self.model = ItemModel(self)
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setMinimumHeight(95)
        self.table.verticalHeader().setDefaultSectionSize(34)
        for i, width in enumerate((70, 115, 100, 171, 91, 91, 91, 73, 180)):
            self.table.setColumnWidth(i, width)
        self.table.horizontalHeader().setSectionResizeMode(8, QHeaderView.Stretch)
        self.table.horizontalHeader().setMinimumSectionSize(50)
        pane.addWidget(self.table, 1)
        panes.addWidget(lower)
        panes.setChildrenCollapsible(False)
        panes.setSizes([390, 300])
        outer.addWidget(panes, 1)
        actions = layout(gap=7)
        self.summary = label("", "detail", wrap=True)
        actions.addWidget(self.summary, 1)
        self.action_buttons = []
        for action, title in (("计入", "确认计入"), ("待核", "待核"), ("排除", "排除")):
            control = button(
                title,
                lambda checked=False, x=action: self.decide(x),
                "flat",
                "ok" if action == "计入" else None,
            )
            self.action_buttons.append(control)
            actions.addWidget(control)
        actions.addWidget(button("关闭", self.reject))
        self.save_button = button("另存复核版", self.save, "primary", "sheet")
        actions.addWidget(self.save_button)
        outer.addLayout(actions)
        if session:
            self.pages.setCurrentIndex(self.pages.findData(session.page))
        self.pages.currentIndexChanged.connect(self.switch_page)
        self.anchor.currentIndexChanged.connect(self.pick_anchor)
        self.model.dataChanged.connect(self.update_counts)
        self.table.selectionModel().currentRowChanged.connect(self.pick_table)
        self.change_page()
        if session and 0 <= session.position < len(self.model.rows):
            self.table.selectRow(session.position)
        QTimer.singleShot(0, self.image.fit)

    def switch_page(self, index):
        if index < 0:
            return
        try:
            self.change_page()
        except (ValueError, OSError) as exc:
            self.pages.blockSignals(True)
            self.pages.setCurrentIndex(self.pages.findData(self.displayed))
            self.pages.blockSignals(False)
            QMessageBox.warning(self, "无法打开此页", str(exc))

    def change_page(self):
        self.cancel_select()
        page = self.pages.currentData()
        records = {k: item for k, item in self.review.lines.items() if item["页码"] == page}
        if getattr(self, "displayed", None) != page:
            self.image.load(self.review.image(page), self.review.pages[page])
            self.displayed = page
        self.anchor.blockSignals(True)
        self.anchor.clear()
        for k, item in records.items():
            self.anchor.addItem(f"{k}    {item['识别原文']}", k)
        self.anchor.blockSignals(False)
        self.anchor.setEnabled(bool(records))
        self.add.setEnabled(True)
        self.model.set_rows([row for row in self.rows if row["图框ID"] in records])
        if self.model.rows:
            self.table.selectRow(0)
        self.pick_anchor()
        self.update_counts()

    def pick_anchor(self):
        key = self.anchor.currentData()
        if key is None:
            self.tip.setText("此页未识别出文字。可框选一行重读或直接补录。")
            self.score.clear()
            return
        entry = self.review.lines[key]
        keys = entry.get("关联标注", "").split("、")
        links = [
            self.review.lines[k]
            for k in keys
            if k in self.review.lines and self.review.lines[k]["页码"] == entry["页码"]
        ]
        self.image.focus_line(entry, links)
        score = entry.get("置信度")
        self.score.setText(self.review.reader(entry) if score is None else f"最低分 {score:.1%}")
        hint = entry.get("核查提示") or "双击明细可修正。仅将已核对的行标为计入，修改后需再次确认。"
        self.tip.setText(("蓝框为关联标注，绿框为当前明细。  " if links else "") + hint)
        row = self.table.currentIndex().row()
        if row >= 0 and self.model.rows[row]["图框ID"] == key:
            return
        match = next((i for i, r in enumerate(self.model.rows) if r["图框ID"] == key), None)
        if match is None:
            self.table.clearSelection()
            self.table.setCurrentIndex(QModelIndex())
        else:
            self.table.selectRow(match)
        self.update_counts()

    def pick_table(self, index, previous):
        if index.isValid():
            key = self.model.rows[index.row()]["图框ID"]
            self.anchor.setCurrentIndex(self.anchor.findData(key))
        self.update_counts()

    def add_row(self):
        if self.anchor.currentData() is None:
            n = self.pages.currentData()
            page = self.review.pages[n]
            area = Selection(n, (0, 0, page["像素宽"], page["像素高"]), "手动补录", None, [])
            self.insert_selection(area, "manual")
            return
        row = {"图框ID": self.anchor.currentData(), "处理": "待核"}
        self.rows.append(row)
        self.model.dirty = True
        self.model.set_rows([*self.model.rows, row])
        self.table.selectRow(len(self.model.rows) - 1)
        self.update_counts()

    def decide(self, action):
        i = self.table.currentIndex().row()
        if i < 0:
            return
        if action == "计入":
            from drawing.scans.review import validate_included

            fields = {k: str(self.model.rows[i].get(k, "")) for k in EDITABLE}
            try:
                validate_included(fields, i + 1)
            except ValueError as exc:
                QMessageBox.warning(self, "请核对填写内容", str(exc))
                return
        self.model.setData(self.model.index(i, 0), action)
        if i + 1 < len(self.model.rows):
            self.table.selectRow(i + 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "save_draft"):
            self.guide.setVisible(self.width() >= 1040)
            compact = self.width() < 910
            self.fit_page.setText("适合" if compact else "适合窗口")
            self.zoom_row.setText("放大" if compact else "放大选区")
            self.save_draft.setText("存档" if compact else "保存进度")
            if getattr(self, "_compact_table", None) != (self.width() < 1070):
                self._compact_table = self.width() < 1070
                widths = (
                    (57, 98, 77, 110, 69, 69, 69, 52)
                    if self._compact_table
                    else (70, 115, 100, 171, 91, 91, 91, 73)
                )
                for i, value in enumerate(widths):
                    self.table.setColumnWidth(i, value)

    def cancel_select(self):
        self.crop.setChecked(False)
        self.grid_tool.setChecked(False)

    def toggle_grid(self, enabled):
        if enabled:
            self.crop.setChecked(False)
        self.grid_tool.setText("取消分列" if enabled else "框选表格")
        self._set_tool(enabled, "框住多行 · 右键取消")

    def toggle_crop(self, enabled):
        if enabled:
            self.grid_tool.setChecked(False)
        self.crop.setText("取消框选" if enabled else "框选重读")
        self._set_tool(enabled, "拖出一行 · 右键取消")

    def _set_tool(self, enabled, hint):
        self.image.set_selecting(enabled)
        self.guide.setText(hint if enabled else "滚轮缩放  ·  拖动平移")
        if enabled:
            self.image.setFocus()

    def show_grid(self, area):
        if area.page != self.pages.currentData():
            return
        dialog = GridDialog(self, area)
        if dialog.exec() == QDialog.Accepted and dialog.keys:
            self.model.dirty = True
            self.change_page()
            self.anchor.setCurrentIndex(self.anchor.findData(dialog.keys[0]))
        dialog.deleteLater()

    def grid_selection(self, n, rect, size):
        # 首次识别保留了文字框，无需为了分列再次调用 OCR。旧进度没有缓存时才局部重读。
        try:
            area = Area.select(
                n,
                rect,
                self.review.words.get(n, []),
                native=self.review.pages[n].get("读取方式") == "PDF 文字层",
            )
        except EmptyArea:
            self.grid_reader.start(reread_area, self.review.image(n), n, size, rect)
            return
        except ValueError as exc:
            QMessageBox.warning(self, "请调整选区", str(exc))
            return
        self.show_grid(area)

    def selected(self, rect):
        grid = self.grid_tool.isChecked()
        self.cancel_select()
        n = self.pages.currentData()
        page = self.review.pages[n]
        size = page["像素宽"], page["像素高"]
        if grid:
            self.grid_selection(n, rect, size)
            return
        header = matching_header(self.review, n, rect)
        self.reader.start(recognize_selection, self.review.image(n), n, size, rect, header)

    def offer_selection(self, selection):
        if selection.page != self.pages.currentData():
            return
        hits = [
            r for r in self.model.rows if overlaps(position(self.review.lines[r["图框ID"]]), selection.rect)
        ]
        i = self.table.currentIndex().row()
        old = (
            self.model.rows[i]
            if i >= 0 and len(selection.records) == 1 and any(r is self.model.rows[i] for r in hits)
            else None
        )
        confirm = SelectionDialog(self, selection, old, bool(hits))
        if confirm.exec() == QDialog.Accepted:
            self.insert_selection(selection, confirm.choice, old)

    def insert_selection(self, selection, action, old=None):
        try:
            key = adopt(
                self.review,
                self.rows,
                selection,
                replace=old if action == "replace" else None,
                manual=action == "manual",
            )
        except ValueError as exc:
            QMessageBox.warning(self, "无法添加明细", str(exc))
            return
        self.model.dirty = True
        self.change_page()
        self.anchor.setCurrentIndex(self.anchor.findData(key))
        if action == "manual" and self.table.currentIndex().isValid():
            self.table.edit(self.model.index(self.table.currentIndex().row(), 2))

    def save_progress(self):
        state = Session(
            self.review, self.rows, self.source, self.pages.currentData(), self.table.currentIndex().row()
        )
        try:
            dest = save_session(state)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法保存进度", str(exc))
            return
        self.model.dirty = False
        QMessageBox.information(
            self,
            "复核进度已保存",
            f"可在「核查结果」点「继续复核」，选择这份进度。请保留整个扫描复核文件夹。\n{dest}",
        )

    def update_counts(self, *_):
        counts = {k: sum(r["处理"] == k for r in self.rows) for k in TONES}
        self.summary.setText("全部页面    " + "    ".join(f"{k} {n}" for k, n in counts.items()))
        self.save_button.setEnabled(bool(self.rows))
        self.pages.setItemText(
            self.pages.currentIndex(), f"第 {self.pages.currentData()} 页 · {len(self.model.rows)} 条"
        )
        for control in self.action_buttons:
            control.setEnabled(self.table.currentIndex().isValid())

    def save(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "另存为新的复核工作簿",
            str(self.folder / f"{Path(self.source).stem}_复核版.xlsx"),
            "Excel 工作簿 (*.xlsx)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if not path:
            return
        try:
            out = self.review.export(Path(path).with_suffix(".xlsx"), self.rows, self.project, self.source)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法保存复核版", str(exc))
            return
        self.model.dirty = False
        QMessageBox.information(self, "复核版已保存", f"已保存新文件，未覆盖原表。\n{out}")

    def reject(self):
        if self.crop.isChecked() or self.grid_tool.isChecked():
            self.cancel_select()
            return
        if (
            self.model.dirty
            and QMessageBox.question(
                self,
                "关闭复核",
                "存在未保存的修改，仍要关闭吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        self.reader.stop()
        self.grid_reader.stop()
        super().reject()


def show_review(owner, result, project, session=None):
    try:
        dialog = ScanDialog(owner, result, project, session)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        QMessageBox.warning(owner, "无法打开扫描复核", str(exc))
        return
    dialog.exec()
