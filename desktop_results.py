# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""离线核查和明细浏览。所有表格用文本单元格显示源图内容。"""

from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QTableView,
    QWidget,
)

from desktop_models import Result
from desktop_style import Choice, button, field, frame, label, layout
from desktop_visuals import GREEN, INK, MUTED, PlanPicture, icon

SEVERITY = {"高": "重点核查", "中": "建议核对", "低": "建议核对", "提": "提示"}
TONES = {
    "重点核查": "#B03934",
    "建议核对": "#A76208",
    "提示": "#456884",
    "计入": GREEN,
    "减少": "#B03934",
    "变更": "#165C93",
    "新增": GREEN,
    "待配对": "#8D550A",
    "待核": "#A76208",
    "排除": MUTED,
}


def open_local(owner, path):
    path = Path(path)
    if not path.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.absolute()))):
        QMessageBox.warning(owner, "无法打开", f"请确认文件未被移动，并已安装关联程序。\n{path}")


class Grid(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.headers = []
        self.rows = []
        self.order = []

    def set_data(self, headers, rows, order):
        self.beginResetModel()
        self.headers = headers
        self.rows = rows
        self.order = order
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.order)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.headers)

    def headerData(self, index, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal and 0 <= index < len(self.headers):
            return self.headers[index]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        text = self.rows[self.order[index.row()]][index.column()]
        if role == Qt.DisplayRole:
            return text.replace("\n", "  ")
        if role == Qt.ToolTipRole:
            return "<qt>" + escape(text[:600]).replace("\n", "<br>") + "</qt>" if text else None
        if role == Qt.ForegroundRole and text in TONES:
            return QColor(TONES[text])
        return None


def issue_fields(row):
    location = "  ".join(str(v) for v in [row.get("布局"), row.get("关联图框Handle")] if v)
    if row.get("中心X") and row.get("中心Y"):
        location += f"   ({row['中心X']}, {row['中心Y']})"
    return [
        SEVERITY.get(row["级别"][:1], "提示"),
        row["问题类型"],
        row.get("对象/编号", ""),
        row.get("详细说明", ""),
        location,
        row.get("原始内容", ""),
    ]


def show_text(headers, data):
    return "\n".join(f"{title}    {value}" for title, value in zip(headers, data, strict=False) if value)


class Results(QWidget):
    def __init__(self, back, cabinet=None, resume=None, offer=None):
        super().__init__()
        self.finished = []
        self.current = None
        self.setObjectName("page")
        outer = layout(self, vertical=True, margin=(26, 22, 26, 20), gap=15)
        line = layout()
        line.addWidget(label("核查结果", "heading"))
        line.addSpacing(6)
        self.quote_status = label("", "tag")
        self.quote_status.setMinimumWidth(45)
        self.quote_status.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.quote_status.setToolTip("导出时的产品小计，不含后续在 Excel 中填写的安装运输费和补项。")
        self.quote_status.hide()
        line.addWidget(self.quote_status)
        line.addStretch()
        self.offer = button("客户报价", offer, "flat", "sheet")
        self.offer.setEnabled(offer is not None)
        self.offer.hide()
        line.addWidget(self.offer)
        if resume:
            self.resume = button("继续复核", resume, "flat", "folder")
            self.resume.setToolTip("打开之前导出的扫描识别记录或复核进度")
            line.addWidget(self.resume)
        self.back_button = button("返回工作台", back, "flat", "back")
        line.addWidget(self.back_button)
        outer.addLayout(line)

        self.empty = frame()
        blank = layout(self.empty, vertical=True, gap=14)
        blank.addStretch()
        art = PlanPicture()
        art.setFixedSize(166, 140)
        blank.addWidget(art, 0, Qt.AlignCenter)
        blank.addWidget(label("还没有导出记录", "h2"), 0, Qt.AlignCenter)
        blank.addWidget(label("导出后可在这里查看问题、原始标注和明细。", "note"), 0, Qt.AlignCenter)
        blank.addWidget(button("添加图纸", back, "primary", "plus"), 0, Qt.AlignCenter)
        blank.addStretch()
        outer.addWidget(self.empty, 1)

        self.panel = QWidget()
        outer.addWidget(self.panel, 1)
        self.panel.hide()
        body = layout(self.panel, vertical=True, gap=14)
        tools = layout()
        self.selector = Choice()
        self.selector.setAccessibleName("已处理的文件")
        self.selector.setMinimumWidth(160)
        self.selector.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.selector.currentIndexChanged.connect(self.choose)
        tools.addWidget(self.selector, 1)
        self.locate = button("定位图纸", self.open_plan, "flat", "search")
        self.locate.setToolTip("在原图的简化布局中查看所选记录，或搜索编号、图层和原文")
        self.locate.hide()
        tools.addWidget(self.locate)
        self.review_scan = button("对照原图", self.open_scan, "flat", "search")
        self.review_scan.hide()
        tools.addWidget(self.review_scan)
        self.cabinet = button("三维核查", lambda: cabinet(self.current) if cabinet else None, "flat", "cube")
        self.cabinet.hide()
        tools.addWidget(self.cabinet)
        self.folder = button("打开目录", self.open_folder, "", "folder")
        self.book = button("打开 Excel", self.open_book, "primary", "sheet")
        tools.addWidget(self.folder)
        tools.addWidget(self.book)
        body.addLayout(tools)
        self.notice = label("", "warning", wrap=True)
        self.notice.hide()
        body.addWidget(self.notice)
        self.failure = frame()
        failure_box = layout(self.failure, vertical=True, margin=22)
        failure_box.addWidget(label("此文件未能导出", "h2"))
        self.failure_message = label("", "detail", wrap=True)
        self.failure_message.setTextInteractionFlags(Qt.TextSelectableByMouse)
        failure_box.addWidget(self.failure_message)
        failure_box.addWidget(
            label("可返回工作台移除该文件或调整设置后重试。其他文件的结果已保留。", "note", wrap=True)
        )
        failure_box.addStretch()
        body.addWidget(self.failure, 1)
        self.success = QWidget()
        body.addWidget(self.success, 1)
        success = layout(self.success, vertical=True, gap=14)
        self.stats = []
        self.metrics = []
        stats = layout(gap=12)
        for color in (INK, "#B23F39", "#A86410", GREEN):
            card = frame()
            box = layout(card, vertical=True, margin=(16, 11, 16, 13), gap=2)
            self.metrics.append(box)
            lbl = label("", "note")
            val = label("", "stat")
            val.setStyleSheet(f"color:{color}")
            box.addWidget(lbl)
            box.addWidget(val)
            stats.addWidget(card, 1)
            self.stats.append((lbl, val))
        success.addLayout(stats)
        area = frame()
        box = layout(area, vertical=True, margin=(15, 12, 15, 12), gap=9)
        controls = layout(gap=6)
        self.tabs = QButtonGroup(self)
        self.issues = button("问题清单", self.switch_view, "tab")
        self.data = button("数据预览", self.switch_view, "tab")
        for b in [self.issues, self.data]:
            b.setCheckable(True)
            self.tabs.addButton(b)
            controls.addWidget(b)
        self.issues.setChecked(True)
        self.filter = Choice()
        self.filter.setAccessibleName("问题级别")
        self.filter.setFixedWidth(126)
        self.filter.addItems(["全部级别", "重点核查", "建议核对", "提示"])
        self.filter.currentIndexChanged.connect(self.reload)
        self.preview = Choice()
        self.preview.setAccessibleName("选择预览表格")
        self.preview.setFixedWidth(144)
        self.preview.currentIndexChanged.connect(self.reload)
        controls.addSpacing(6)
        controls.addWidget(self.filter)
        controls.addWidget(self.preview)
        controls.addStretch()
        self.search = field("搜索编号、名称或原文")
        self.search.setMinimumWidth(185)
        self.search.setMaximumWidth(280)
        self.search.addAction(icon("search", MUTED), self.search.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self.reload)
        controls.addWidget(self.search, 1)
        box.addLayout(controls)
        self.table = QTableView()
        self.model = Grid()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(35)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.selectionModel().currentRowChanged.connect(self.select_row)
        self.table.doubleClicked.connect(self.show_related)
        self.table.setMinimumHeight(95)
        box.addWidget(self.table, 1)
        info = layout()
        self.count = label("", "small")
        info.addWidget(self.count, 1)
        self.related = button("查看同编号", self.show_related, "flat", "sheet")
        self.related.setToolTip("只显示与当前问题编号一致的下料行。返回问题清单可继续核对。")
        self.related.hide()
        info.addWidget(self.related)
        self.copy_button = button("复制所选行", self.copy, "flat", "copy")
        info.addWidget(self.copy_button)
        box.addLayout(info)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAcceptDrops(False)
        self.detail.setStyleSheet(
            "QPlainTextEdit{border:0;background:#F0F6F4;color:#33534E;font-size:13px;padding:6px;}"
        )
        self.detail.setFixedHeight(102)
        box.addWidget(self.detail)
        success.addWidget(area, 1)
        self.sections = (outer, body, success, box)
        self.compact = False

    def set_compact(self, compact):
        if compact == self.compact:
            return
        self.compact = compact
        outer, body, success, area = self.sections
        outer.setContentsMargins(*((16, 9, 16, 9) if compact else (26, 22, 26, 20)))
        for box, gap in zip((outer, body, success, area), (15, 14, 14, 9), strict=True):
            box.setSpacing(6 if compact else gap)
        area.setContentsMargins(*((10, 6, 10, 6) if compact else (15, 12, 15, 12)))
        for box, (_, value) in zip(self.metrics, self.stats, strict=True):
            box.setDirection(QBoxLayout.LeftToRight if compact else QBoxLayout.TopToBottom)
            box.setContentsMargins(*((9, 3, 9, 3) if compact else (16, 11, 16, 13)))
            value.setAlignment((Qt.AlignRight if compact else Qt.AlignLeft) | Qt.AlignVCenter)
        self.detail.setFixedHeight(71 if compact else 102)
        self.table.setMinimumHeight(77 if compact else 95)

    def set_results(self, finished, notice=""):
        self.finished = list(finished)
        self.current = None
        self.quote_status.hide()
        self.offer.hide()
        self.notice.setText(notice)
        self.notice.setVisible(bool(notice))
        self.panel.setVisible(bool(finished))
        self.empty.setVisible(not finished)
        self.selector.blockSignals(True)
        self.selector.clear()
        for i, (title, value) in enumerate(finished, 1):
            suffix = "  ·  失败" if isinstance(value, str) else ""
            self.selector.addItem(f"{i}/{len(finished)}    {title}{suffix}")
            self.selector.setItemData(i - 1, title, Qt.ToolTipRole)
        chosen = next((i for i, (_, result) in enumerate(finished) if isinstance(result, Result)), 0)
        self.selector.setCurrentIndex(chosen)
        self.selector.blockSignals(False)
        if finished:
            self.choose(chosen)

    def choose(self, index):
        if not 0 <= index < len(self.finished):
            return
        result = self.finished[index][1]
        failed = isinstance(result, str)
        self.current = None
        self.quote_status.hide()
        self.failure.setVisible(failed)
        self.success.setVisible(not failed)
        self.folder.setEnabled(not failed)
        self.book.setEnabled(not failed)
        self.offer.setVisible(not failed and bool(result.counts.get("total")))
        self.locate.setVisible(not failed and bool(result.locator))
        self.review_scan.setVisible(not failed and bool(result.counts.get("ocr_pages")))
        self.cabinet.setVisible(
            not failed and bool(result.counts.get("spatial") or result.outlines or result.fit_cases)
        )
        if failed:
            self.failure_message.setText(result)
            return
        self.book.setToolTip(result.workbook)
        self.folder.setToolTip(result.folder)
        stats = result.counts
        if stats["total"]:
            first, last = ("报价明细", "total"), ("待核明细", "pending")
            if "subtotal_cents" in stats:
                amount = stats["subtotal_cents"]
                text = f"计入 {stats['included']:,} 行    ·    产品小计 ¥{amount // 100:,}.{amount % 100:02d}"
            elif stats["included"]:
                text = f"计入 {stats['included']:,} 行    ·    {stats['unpriced']:,} 行待填价"
            else:
                text = "暂无计入行"
            self.quote_status.setText(text)
            self.quote_status.show()
        elif stats.get("spatial"):
            first, last = ("三维板件", "spatial"), ("几何问题", "geometry")
        elif stats.get("ocr_pages"):
            first, last = ("扫描页数", "ocr_pages"), ("文字框", "ocr_cells")
        elif stats["index"] or stats["materials"]:
            first, last = ("图纸目录", "index"), ("材料条目", "materials")
        else:
            first, last = ("可用清单", None), ("核查提示", "info")
        for (name, key), (lbl, val) in zip(
            [first, ("重点核查", "high"), ("建议核对", "review"), last], self.stats, strict=True
        ):
            lbl.setText(name)
            val.setText(f"{stats[key] if key else len(result.previews):,}")
        self.previous_issue = None
        self.related_code = ""
        self.codes = {row[1] for row in result.previews.get("下料明细", ([], [], 0))[1] if row[1]}
        self.preview.clear()
        self.preview.addItems(list(result.previews))
        self.data.setEnabled(bool(result.previews))
        self.filter.setCurrentIndex(0)
        self.issues.setChecked(True)
        self.current = result
        self.switch_view()

    def switch_view(self):
        checking = self.issues.isChecked()
        self.filter.setVisible(checking)
        self.preview.setVisible(not checking)
        self.related_code = ""
        restore = self.previous_issue if checking else None
        self.previous_issue = None
        self.search.setText(restore[0] if restore else "")
        self.reload()
        if restore and 0 <= restore[1] < self.model.rowCount():
            self.table.selectRow(restore[1])

    def show_related(self):
        index = self.table.currentIndex()
        if not self.issues.isChecked() or not index.isValid() or not self.current:
            return
        code = self.model.rows[self.model.order[index.row()]][2]
        if code not in self.codes:
            return
        previous = (self.search.text(), index.row())
        self.preview.setCurrentText("下料明细")
        self.data.click()
        self.previous_issue = previous
        self.related_code = code
        self.search.setText(code)

    def reload(self):
        if self.current is None:
            return
        checking = self.issues.isChecked()
        phrase = self.search.text().strip().casefold()
        self.related.hide()
        if checking or self.preview.currentText() != "下料明细" or self.search.text() != self.related_code:
            self.related_code = ""
        if checking:
            headers = ["级别", "问题类型", "对象 / 编号", "处理建议"]
            rows = [issue_fields(row) for row in self.current.issues]
            total = self.current.counts["issues"]
            widths = [96, 184, 116]
        else:
            which = self.preview.currentText()
            if which not in self.current.previews:
                return
            headers, rows, total = self.current.previews[which]
            widths = (
                [74, 83, 145, 68, 68, 68, 56, 62, 77, 56, 84, 100, 220]
                if which == "下料明细"
                else [
                    280
                    if k in ("原始行", "文字内容", "原始标注", "图名", "使用部位/说明", "名称/值")
                    else 85
                    if k in ("序号", "图幅", "等级", "比例", "数量")
                    else 148
                    for k in headers
                ]
            )
        severity = self.filter.currentText() if checking and self.filter.currentIndex() != 0 else ""
        order = [
            idx
            for idx, row in enumerate(rows)
            if (not severity or row[0] == severity)
            and (
                row[1] == self.related_code
                if self.related_code
                else not phrase or phrase in " ".join(row).casefold()
            )
        ]
        self.model.set_data(headers, rows, order)
        self.table.horizontalHeader().setStretchLastSection(False)
        for c, width in enumerate(widths):
            self.table.setColumnWidth(c, width)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.scrollToTop()
        self.table.horizontalScrollBar().setValue(0)
        extra = (
            f"    仅预览前 {len(rows)} 行，完整内容见 Excel" if total > len(rows) else "    完整内容见 Excel"
        )
        label = "同编号" if self.related_code else "显示"
        self.count.setText(f"{label} {len(order)} / {total} 条" + extra)
        self.copy_button.setEnabled(bool(order))
        if order:
            self.table.selectRow(0)
            self.select_row(self.model.index(0, 0))
        else:
            self.detail.setPlainText(
                "未发现规则命中的问题，正式下料前仍请核对原图。"
                if not total and checking
                else "没有匹配项，请更换筛选条件或搜索词。"
            )

    def select_row(self, index):
        if not index.isValid() or not 0 <= index.row() < len(self.model.order):
            return
        values = self.model.rows[self.model.order[index.row()]]
        if self.issues.isChecked():
            self.related.setVisible(values[2] in self.codes)
            text = values[1] + "    " + values[2] + "\n" + values[3]
            if values[4]:
                text += "\n定位    " + values[4]
            if values[5]:
                text += "\n原文    " + values[5]
        elif self.preview.currentText() == "下料明细":
            row, code, name, length, width, thickness, pieces, action, frame, unit, price, amount, note = (
                values
            )
            dims = " × ".join(value or "?" for value in (length, width, thickness))
            text = (
                f"报价第 {row} 行    {code or '未编号'}    {name or '未命名'}    {action}\n"
                f"规格    {dims} mm    数量    {pieces or '?'}    图框    {frame or '未标注'}"
            )
            text += f"\n单价    {price or '待填'} 元 / {unit or '待确认'}    计入金额    {amount or '—'}"
            if note:
                text += "\n工艺与核对事项    " + note
        else:
            text = show_text(self.model.headers, values)
        self.detail.setPlainText(text)

    def copy(self):
        QApplication.clipboard().setText(self.detail.toPlainText())

    def source_row(self):
        index = self.table.currentIndex()
        if not self.current or not index.isValid() or not 0 <= index.row() < len(self.model.order):
            return {}
        number = self.model.order[index.row()]
        if self.issues.isChecked():
            return self.current.issues[number]
        if self.preview.currentText() == "下料明细" and number < len(self.current.sources):
            return self.current.sources[number]
        return dict(zip(self.model.headers, self.model.rows[number]))

    def open_plan(self):
        if self.current and self.current.locator:
            from drawing.ui.locator import open_locator

            open_locator(self, self.current.locator, self.source_row())

    def open_scan(self):
        if self.current:
            from drawing.ui.scan_review import show_review

            show_review(self, self.current, getattr(self, "project", None))

    def open_book(self):
        if self.current:
            open_local(self, Path(self.current.folder) / self.current.workbook)

    def open_folder(self):
        if self.current:
            open_local(self, self.current.folder)
