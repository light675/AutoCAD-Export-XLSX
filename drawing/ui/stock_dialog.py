# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""确认图纸后的原板试算。仅对当前版本显示预览，修改参数后须重算。"""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QDoubleSpinBox, QMessageBox

from desktop_style import Choice, button, frame, label, layout
from drawing.millwork.plan import fmt
from drawing.millwork.stock import StockOptions
from drawing.millwork.stock_books import COVER_ROWS, number, page_offset
from drawing.millwork.stock_job import preview_stock

from .offer_preview import Preview
from .save_job import SaveJob


class StockDialog(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.snapshot = None
        self.saved = None
        self.setWindowTitle("原板试排  ·  全屋木作")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setStyleSheet("QDialog{background:#F1F5F4}")
        screen = self.screen().availableGeometry()
        self.resize(min(1080, screen.width() - 48), min(790, screen.height() - 80))
        outer = layout(self, vertical=True, margin=14, gap=9)
        header = layout(gap=8)
        header.addWidget(label("原板试排", "heading"))
        project = page.plan.project
        size = f"{fmt(project['stock_length'])} × {fmt(project['stock_width'])} mm"
        header.addWidget(label(f"原板 {size}    /    成品 {page.plan.count} 件", "detail"), 1)
        self.result = label("", "lead")
        header.addWidget(self.result)
        outer.addLayout(header)
        opts = frame()
        form = layout(opts, margin=(12, 8, 12, 8), gap=9)
        self.saw = self.distance(form, "锯缝", 3.2, 50)
        self.trim = self.distance(form, "单边修边", 5, 500)
        flags = layout(vertical=True, gap=4)
        self.rotate = QCheckBox("允许未指定纹理的板件转 90°")
        self.casing = QCheckBox("将门套也按板材试算")
        self.casing.setEnabled(any(u.section == "casings" for u in page.plan.units))
        for box in (self.rotate, self.casing):
            flags.addWidget(box)
            box.toggled.connect(self.invalidate)
        form.addLayout(flags, 1)
        self.calculate = button("开始试排", self.preview, "primary")
        form.addWidget(self.calculate)
        outer.addWidget(opts)
        links = layout(gap=8)
        self.jump = Choice()
        self.jump.setSizeAdjustPolicy(Choice.AdjustToMinimumContentsLengthWithIcon)
        self.jump.setMinimumContentsLength(16)
        self.jump.setAccessibleName("跳到指定原板或待核清单")
        self.jump.activated.connect(self.goto)
        links.addWidget(self.jump, 1)
        self.pending = button("查看待核", self.goto_holds, "flat")
        links.addWidget(self.pending)
        outer.addLayout(links)
        self.viewer = Preview()
        self.viewer.size.setChecked(False)
        outer.addWidget(self.viewer.panel, 1)
        foot = layout(gap=8)
        self.note = label("", "small", wrap=True)
        foot.addWidget(self.note, 1)
        foot.addWidget(button("关闭", self.reject, "flat"))
        self.export = button("另存试排图和表格", self.save, "", "sheet")
        foot.addWidget(self.export)
        outer.addLayout(foot)
        self.viewer.page.valueChanged.connect(self.sync)
        self.invalidate()

    def distance(self, row, title, value, limit):
        field = QDoubleSpinBox()
        field.setAccessibleName(title + "毫米")
        field.setDecimals(3)
        field.setRange(0, limit)
        field.setValue(value)
        field.setSingleStep(0.1)
        field.setSuffix(" mm")
        field.setMinimumWidth(92)
        field.valueChanged.connect(self.invalidate)
        row.addWidget(label(title, "field"))
        row.addWidget(field)
        return field

    def invalidate(self, *_):
        self.snapshot = None
        self.result.clear()
        self.viewer.clear(
            "请按现场设备核实示例锯缝和修边量，再点「开始试排」。\n定向纹理保持原向。可能使用成品线条的门套默认单列待核。"
        )
        self.jump.clear()
        self.jump.hide()
        self.pending.hide()
        self.export.setEnabled(False)
        self.note.setText("按材质和厚度分组，分开列出超限和待核件。不改变图纸和报价。")

    def preview(self):
        self.invalidate()
        options = StockOptions(
            self.saw.value(), self.trim.value(), self.rotate.isChecked(), self.casing.isChecked()
        )
        page = self.page
        feedback = page.ai_review.last_review
        measurement = page.latest_check[1] if page.latest_check and not feedback else None
        fn = partial(
            preview_stock,
            page.product.folder,
            options,
            brief_id=page.product.brief_id,
            feedback=feedback,
            measurement=measurement,
        )
        snapshot = SaveJob(self, fn, caption="核对成品、计算直切排法与待核板件…").run()
        if snapshot:
            self.present(snapshot)

    def present(self, snapshot):
        self.snapshot = snapshot
        t = snapshot.layout
        self.result.setText(f"试排 {len(t.sheets)} 张    排入 {t.placed} 件    待核 {len(t.held)} 件")
        offset = page_offset(t)
        self.jump.addItem("材料试算总览", 1)
        self.held_start = offset - (len(t.held) + COVER_ROWS - 1) // COVER_ROWS + 1
        if t.held:
            self.jump.addItem(f"暂未排入    {len(t.held)} 件", self.held_start)
        for i, s in enumerate(t.sheets, 1):
            self.jump.addItem(
                f"{number(i)}    {s.batch[0]}    /    {fmt(s.batch[1])} mm    /    {len(s.placements)} 件    /    占用率 {s.used / t.area:.1%}",
                offset + i,
            )
        self.viewer.set_pdf(snapshot.pdf)
        self.jump.show()
        self.pending.setVisible(bool(t.held))
        self.export.setEnabled(True)
        self.note.setText(t.assumptions + "。请复核余量与工艺，试算不可直接用于采购或开料。")

    def goto(self, idx):
        if idx >= 0:
            self.viewer.page.setValue(self.jump.itemData(idx))

    def goto_holds(self):
        self.viewer.page.setValue(self.held_start)

    def sync(self, value):
        if self.snapshot:
            idx = self.jump.findData(value)
            if idx < 0:
                idx = int(value >= self.held_start)
            self.jump.setCurrentIndex(idx)

    def save(self):
        if not self.snapshot:
            return
        self.saved = SaveJob(
            self, self.snapshot.save, self.page.owner.output, caption="保存独立试排图与板件位置表…"
        ).run()
        if self.saved:
            reply = QMessageBox.question(
                self,
                "已保存试算副本",
                str(self.saved) + "\n\n是否打开新目录？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.Yes:
                self.page.browse(self.saved)
