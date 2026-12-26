# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""导出工作台和选项页。"""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHeaderView,
    QMessageBox,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from desktop_models import DEMO_NAME, PRICE_UNITS, Project, source_paths
from desktop_style import (
    Choice,
    button,
    card_title,
    field,
    frame,
    label,
    labeled,
    layout,
    scroll_panel,
)
from desktop_visuals import MUTED, PlanPicture
from drawing.scans.types import ScanSettings


def pick_files(owner):
    return QFileDialog.getOpenFileNames(
        owner,
        "添加图纸、扫描件或下料表",
        "",
        "全部支持的文件 (*.dxf *.dwg *.csv *.xlsx *.pdf *.jpg *.jpeg *.png *.tif *.tiff *.bmp *.webp);;"
        "CAD 图纸 (*.dxf *.dwg);;扫描件 (*.pdf *.jpg *.jpeg *.png *.tif *.tiff *.bmp *.webp);;下料表 (*.csv *.xlsx)",
    )[0]


class Sources(QFrame):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.files = []
        self.enabled = True
        outer = layout(self, vertical=True, margin=(19, 13, 19, 18), gap=9)
        header = card_title("原始图纸", "file")
        self.count = label("", "note")
        self.clear = button("清空", self.reset, "bare")
        self.add = button("添加文件", self.browse, "flat", "plus")
        self.more = button("添加文件夹", self.directory, "flat", "folder")
        self.sample = button("试用 DXF", lambda: self.append([None]), "flat", "sample")
        self.gallery = button("更多样例", style="flat")
        for w in (self.count, self.clear, self.more, self.add, self.sample, self.gallery):
            header.addWidget(w)
        outer.addLayout(header)
        self.zone = frame("drop")
        drop = layout(self.zone, margin=(18, 4, 20, 4), gap=16)
        self.picture = PlanPicture()
        self.picture.setFixedSize(118, 100)
        self.zone.setMinimumHeight(94)
        drop.addWidget(self.picture)
        text = layout(vertical=True, gap=6)
        text.addStretch()
        text.addWidget(label("拖入图纸、扫描件或下料表", "lead"))
        text.addWidget(label("DWG、DXF、PDF、图片、CSV、XLSX，可批量导出", "note", wrap=True))
        text.addStretch()
        drop.addLayout(text, 1)
        drop.addWidget(button("选择文件", self.browse, "primary", "plus"))
        drop.addWidget(button("文件夹", self.directory, "", "folder"))
        outer.addWidget(self.zone)
        self.table = QTableWidget(0, 4)
        table = self.table
        table.setHorizontalHeaderLabels(["文件名", "大小", "状态", ""])
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.setColumnWidth(1, 98)
        table.setColumnWidth(2, 125)
        table.setColumnWidth(3, 50)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(35)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        outer.addWidget(table)
        self.refresh()

    def browse(self):
        self.add_paths(pick_files(self))

    def directory(self):
        folder = QFileDialog.getExistingDirectory(self, "添加文件夹内的 DWG 和 DXF 图纸")
        if folder:
            self.add_paths([folder])

    def add_paths(self, paths):
        good, warnings = source_paths(paths)
        self.append(good)
        if warnings:
            QMessageBox.information(
                self,
                "部分文件未添加",
                "\n".join(warnings[:5])
                + (f"\n另有 {len(warnings) - 5} 条提示。" if len(warnings) > 5 else ""),
            )

    def reset(self):
        self.files.clear()
        self.refresh()

    def append(self, items):
        if not self.enabled:
            return
        self.files = list(dict.fromkeys([*self.files, *items]))
        self.refresh()

    def remove(self, item):
        if self.enabled and item in self.files:
            self.files.remove(item)
            self.refresh()

    def refresh(self):
        empty = not self.files
        for w in (self.table, self.count, self.clear, self.add, self.more):
            w.setVisible(not empty)
        self.zone.setVisible(empty)
        self.sample.setVisible(empty)
        self.gallery.setVisible(empty)
        self.count.setText(f"{len(self.files)} 个文件")
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.files))
        self.table.setFixedHeight(36 + 35 * min(4, max(2, len(self.files))))
        for i, item in enumerate(self.files):
            try:
                size = item.stat().st_size if item else None
                display = (
                    f"{size / 1048576:.1f} MB"
                    if size and size >= 1048576
                    else f"{max(1, round(size / 1024))} KB"
                    if size is not None
                    else "内置样例"
                )
            except OSError:
                display = "不可读"
            title = QTableWidgetItem(item.name if item else DEMO_NAME)
            title.setToolTip(str(item) if item else "会在输出目录附上自动生成的样例 DXF")
            self.table.setItem(i, 0, title)
            self.table.setItem(i, 1, QTableWidgetItem(display))
            self.status(i, "等待导出")
            remove = button("", lambda checked=False, item=item: self.remove(item), "bare", "x", color=MUTED)
            remove.setAccessibleName("移除 " + title.text())
            remove.setToolTip("移除文件")
            self.table.setCellWidget(i, 3, remove)
        self.changed.emit()

    def status(self, row, caption, color=MUTED):
        from PySide6.QtGui import QColor

        cell = QTableWidgetItem(caption)
        cell.setForeground(QColor(color))
        self.table.setItem(row, 2, cell)
        if self.enabled is False:
            self.table.scrollToItem(cell)

    def lock(self, value):
        self.enabled = not value
        for w in (self.clear, self.add, self.more, self.sample, self.gallery, self.zone):
            w.setEnabled(not value)
        for row in range(self.table.rowCount()):
            self.table.cellWidget(row, 3).setEnabled(not value)


class Details(QWidget):
    def __init__(self):
        super().__init__()
        self.logo_path = ""
        self.edits = {}
        row = layout(self, gap=16)

        def edit(name, placeholder, title, limit=120):
            widget = field(placeholder, limit)
            widget.setObjectName(name)
            self.edits[name] = widget
            return labeled(title, widget)

        left, right = frame(), frame()
        row.addWidget(left, 1)
        row.addWidget(right, 1)
        business = layout(left, vertical=True, margin=(19, 16, 19, 18), gap=12)
        client = layout(right, vertical=True, margin=(19, 16, 19, 18), gap=12)
        top = card_title("公司资料", "company")
        self.remember = QCheckBox("记住公司资料")
        self.remember.setMinimumHeight(28)
        self.remember.setToolTip(
            "勾选并开始导出后，在本机保存公司资料和标志路径。取消勾选将清除已保存的公司资料。"
        )
        top.addWidget(self.remember)
        business.addLayout(top)
        business.addLayout(edit("company", "如  某某定制家居有限公司", "公司名称"))
        pair = layout(gap=12)
        pair.addLayout(edit("contact", "经办人", "联系人", 40), 2)
        pair.addLayout(edit("company_phone", "手机或座机", "联系电话", 50), 3)
        business.addLayout(pair)
        business.addLayout(edit("company_address", "填写公司或工厂地址", "公司地址", 250))
        logo = layout(gap=7)
        self.logo = button("添加标志", self.choose_logo, "", "logo")
        self.logo.setFixedHeight(38)
        self.logo_name = label("PNG 或 JPG，可选", "small")
        self.logo_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.clear_logo = button("", lambda: self.set_logo(""), "bare", "x", color=MUTED)
        self.clear_logo.setToolTip("移除公司标志")
        self.clear_logo.hide()
        logo.addWidget(self.logo)
        logo.addWidget(self.logo_name, 1)
        logo.addWidget(self.clear_logo)
        business.addLayout(logo)
        top = card_title("客户与项目", "customer")
        self.clear_customer = button("清空客户资料", self.reset_customer, "flat")
        top.addWidget(self.clear_customer)
        client.addLayout(top)
        client.addLayout(edit("project", "如  客厅电视柜", "项目名称", 120))
        pair = layout(gap=12)
        pair.addLayout(edit("customer", "留空从图纸读取", "客户名称", 80), 1)
        pair.addLayout(edit("customer_phone", "填写联系电话", "客户电话", 50), 1)
        client.addLayout(pair)
        client.addLayout(edit("address", "填写安装或交付地址", "安装地址", 250))
        self.note = field("项目备注、材料或工艺说明（可选）", 500)
        client.addWidget(self.note)

    def reset_customer(self):
        for key in ("customer", "customer_phone", "project", "address"):
            self.edits[key].clear()
        self.note.clear()

    def set_logo(self, path):
        self.logo_path = path
        name = Path(path).name if path else ""
        self.logo_name.setText(
            (name[:16] + "…" + name[-6:] if len(name) > 24 else name) or "PNG 或 JPG，可选"
        )
        self.logo_name.setToolTip(path)
        self.clear_logo.setVisible(bool(path))
        self.logo.setText("更换标志" if path else "添加标志")

    def choose_logo(self):
        path = QFileDialog.getOpenFileName(self, "选择公司标志", "", "公司标志 (*.png *.jpg *.jpeg)")[0]
        if path:
            self.set_logo(path)

    def load(self, values):
        for key, value in values.items():
            if key == "logo":
                self.set_logo(value)
            elif key in self.edits:
                self.edits[key].setText(value)
        self.remember.setChecked(bool(values))

    def values(self):
        return {
            **{k: v.text().strip() for k, v in self.edits.items()},
            "logo": self.logo_path,
            "note": self.note.text().strip(),
        }


class Settings:
    def __init__(self, back):
        self.page, outer = scroll_panel()
        top = layout()
        top.addWidget(label("导出设置", "heading"))
        top.addStretch()
        self.reset_button = button("恢复默认设置", self.reset, "flat")
        top.addWidget(self.reset_button)
        top.addWidget(button("返回工作台", back, "flat", "back"))
        outer.addLayout(top)
        outer.addWidget(label("以下选项用于本次打开软件期间的所有文件。", "note"))

        def section(title, glyph):
            box = frame()
            outer.addWidget(box)
            body = layout(box, vertical=True, margin=(20, 14, 20, 16), gap=11)
            body.addLayout(card_title(title, glyph))
            return body

        output = section("报价与文件", "sheet")
        self.title = field("全屋定制产品报价表", 50)
        self.csv = QCheckBox("图纸与扫描件同时导出 CSV")
        row = layout(gap=20)
        row.addLayout(labeled("报价表标题", self.title), 1)
        row.addWidget(self.csv, 0, Qt.AlignBottom)
        output.addLayout(row)
        self.worksheet = field("自动识别，存在多张明细时请填写准确的工作表名", 31)
        output.addLayout(labeled("Excel 下料工作表 · 可选", self.worksheet))
        self.prices = {}
        rates = layout(gap=12)
        for unit in PRICE_UNITS:
            self.prices[unit] = field("未定价", 14)
            rates.addLayout(labeled(f"元 / {unit}", self.prices[unit]), 1)
        output.addLayout(rates)
        output.addWidget(
            label(
                "单价将填入 Excel 的分类单价页。留空表示待定，填 0 表示免费。下料表中填写的单价优先。",
                "note",
                wrap=True,
            )
        )
        stock = section("板材尺寸核查", "checks")
        self.stock = QCheckBox("检查板件能否放入指定尺寸的整板")
        self.length = field("例如 2440", 12)
        self.width = field("例如 1220", 12)
        self.stock.toggled.connect(self.length.setEnabled)
        self.stock.toggled.connect(self.width.setEnabled)
        stock.addWidget(self.stock)
        dims = layout()
        dims.addLayout(labeled("板材长度（mm）", self.length))
        dims.addLayout(labeled("板材宽度（mm）", self.width))
        stock.addLayout(dims)
        stock.addWidget(
            label(
                "只检查按面积计费的板件，允许旋转 90°。超出时标为待核，纹理方向、锯缝和拼接需另行确认。",
                "note",
                wrap=True,
            )
        )
        layers = section("图纸识别", "settings")
        self.unit = Choice()
        for title, value in [("毫米   mm", "mm"), ("厘米   cm", "cm"), ("米   m", "m"), ("英寸   in", "in")]:
            self.unit.addItem(title, value)
        self.layouts = field("默认全部，如 Model")
        self.frames = field("自动查找常用图框图层")
        self.parts = field("自动查找常用板件图层")
        for name, a, other, b in [
            ("几何坐标单位", self.unit, "指定布局", self.layouts),
            ("图框图层", self.frames, "板件图层", self.parts),
        ]:
            pair = layout(gap=14)
            pair.addLayout(labeled(name, a), 1)
            pair.addLayout(labeled(other, b), 1)
            layers.addLayout(pair)
        layers.addWidget(
            label(
                "多个名称用逗号隔开，填写后将替换自动识别列表。坐标单位只影响几何，文字尺寸按标注换算。",
                "note",
                wrap=True,
            )
        )
        scan = section("扫描识别 · 离线 OCR", "search")
        self.rotation = Choice()
        for title, angle in [
            ("自动摆正", "auto"),
            ("原方向", "0"),
            ("顺时针 90°", "90"),
            ("旋转 180°", "180"),
            ("逆时针 90°", "270"),
        ]:
            self.rotation.addItem(title, angle)
        self.dpi = Choice()
        for dpi, note in [(220, "标准"), (300, "小字"), (160, "快速"), (400, "精细")]:
            self.dpi.addItem(f"{note} · {dpi} dpi", dpi)
        self.first = field("1", 6)
        self.last = field("末页", 6)
        selectors = layout(gap=14)
        for name, widget, weight in [
            ("PDF 清晰度", self.dpi, 3),
            ("文字方向", self.rotation, 3),
            ("起始页", self.first, 2),
            ("结束页", self.last, 2),
        ]:
            selectors.addLayout(labeled(name, widget), weight)
        scan.addLayout(selectors)
        self.tiling = QCheckBox("分块识别大图中的小字")
        self.pdf_text = QCheckBox("自动方向下优先读取 PDF 文字层")
        self.pdf_text.setToolTip(
            "仅用于文字完整的 PDF。图片、混排或疑似隐藏文字的页面会改用 OCR。取消勾选可强制 OCR。"
        )
        self.rotation.currentIndexChanged.connect(lambda i: self.pdf_text.setEnabled(i == 0))
        scan.addWidget(self.tiling)
        scan.addWidget(self.pdf_text)
        scan.addWidget(
            label("每次最多 100 页。扫描明细默认待核，可在结果页对照原图修正后另存。", "note", wrap=True)
        )
        from drawing.ui.api_card import ApiCard

        api = section("本机接口 · 开发者选项", "lock")
        self.api = ApiCard()
        api.addWidget(self.api)
        outer.addStretch()
        self.reset()

    def summary(self):
        info = ["Excel + CSV" if self.csv.isChecked() else "仅 Excel"]
        units = sum(bool(w.text().strip()) for w in self.prices.values())
        if units:
            info.append(f"已填 {units} 项单价")
        if self.stock.isChecked():
            info.append("核查板材尺寸")
        if self.unit.currentIndex() or any(
            edit.text().strip() for edit in (self.layouts, self.frames, self.parts)
        ):
            info.append("自定义识别")
        return "    ·    ".join(info)

    def reset(self):
        self.title.setText("全屋定制产品报价表")
        self.csv.setChecked(True)
        self.stock.setChecked(False)
        self.unit.setCurrentIndex(0)
        self.rotation.setCurrentIndex(0)
        self.dpi.setCurrentIndex(0)
        self.first.clear()
        self.last.clear()
        self.tiling.setChecked(True)
        self.pdf_text.setChecked(True)
        for control in (
            *self.prices.values(),
            self.length,
            self.width,
            self.frames,
            self.parts,
            self.layouts,
            self.worksheet,
        ):
            control.clear()
        self.length.setEnabled(False)
        self.width.setEnabled(False)

    @staticmethod
    def decimal(edit, label):
        text = edit.text().strip()
        if not re.fullmatch(r"\d{1,9}(?:\.\d{1,4})?", text):
            edit.setFocus()
            raise ValueError(f"{label}请填写非负数字，最多 4 位小数。")
        return float(text)

    def project(self, details):
        def names(widget):
            return tuple(part.strip() for part in re.split("[,，;；]", widget.text()) if part.strip())

        prices = {
            key: self.decimal(edit, f"每{key}单价")
            for key, edit in self.prices.items()
            if edit.text().strip()
        }
        stock = None
        if self.stock.isChecked():
            stock = (self.decimal(self.length, "板材长度"), self.decimal(self.width, "板材宽度"))
        start, end = self.first.text().strip(), self.last.text().strip()
        if any(s and not re.fullmatch(r"[0-9]+", s) for s in (start, end)):
            raise ValueError("扫描件的起始页和结束页请填正整数，留空表示不限制。")
        project = Project(
            scan=ScanSettings(
                rotation=self.rotation.currentData(),
                dpi=self.dpi.currentData(),
                first=int(start or 1),
                last=int(end) if end else None,
                tile=self.tiling.isChecked(),
                pdf_text=self.pdf_text.isChecked(),
            ),
            **details.values(),
            title=self.title.text(),
            worksheet=self.worksheet.text().strip(),
            unit=self.unit.currentData(),
            save_csv=self.csv.isChecked(),
            prices=prices,
            sheet_size=stock,
            frame_layers=names(self.frames),
            part_layers=names(self.parts),
            layouts=names(self.layouts),
        )
        project.validate()
        return project
