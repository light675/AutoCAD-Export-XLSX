# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""Windows 扫描面板。设备断开时仍可选用已有扫描文件。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QFileDialog, QListWidget, QStackedWidget

from desktop_style import button, frame, label, layout
from drawing.scans.acquire import acquire, status
from drawing.scans.stack import RASTER, merge_images

from .save_job import SaveJob


class ScannerDialog(QDialog):
    def __init__(self, parent, output):
        super().__init__(parent)
        self.folder = output / "扫描原稿"
        self.paths = []
        self.setWindowTitle("扫描图纸")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        screen = self.screen().availableGeometry()
        self.resize(min(735, screen.width() - 48), min(548, screen.height() - 60))
        box = layout(self, vertical=True, margin=18, gap=11)
        head = layout()
        head.addWidget(label("扫描纸质图纸", "h2"))
        head.addStretch()
        head.addWidget(button("重新检测", self.detect, "flat"))
        box.addLayout(head)
        card = frame()
        top = layout(card, vertical=True, margin=13, gap=9)
        self.state = label("点击重新检测以列出可用的 Windows 扫描仪。", "detail", wrap=True)
        top.addWidget(self.state)
        line = layout(gap=8)
        self.scan = button("选择设备并扫描", self.capture, "primary", "plus")
        self.scan.setEnabled(False)
        line.addWidget(self.scan)
        line.addWidget(button("导入扫描文件", self.files, "", "folder"))
        line.addStretch()
        top.addLayout(line)
        top.addWidget(
            label(
                "纸质明细表可先试 300 dpi。大图建议分区扫描。连续进纸请核对实际返回页数，必要时使用设备软件另存多页文件。",
                "note",
                wrap=True,
            )
        )
        box.addWidget(card)
        tools = layout(gap=7)
        self.bundle = QCheckBox("按顺序合并图片")
        self.bundle.setToolTip("至少两张图片。合并为多页 TIFF，一次导出一份表。PDF 单独识别。")
        tools.addWidget(self.bundle)
        tools.addStretch()
        self.up = button("上移", lambda: self.move_file(-1), "flat")
        self.down = button("下移", lambda: self.move_file(1), "flat")
        self.remove = button("移除", self.remove_file, "flat")
        for control in (self.up, self.down, self.remove):
            tools.addWidget(control)
        box.addLayout(tools)
        self.pages = QStackedWidget()
        empty = label("还没有扫描件。可连续扫描，或一次选取多张图片。", "note", wrap=True)
        empty.setAlignment(Qt.AlignCenter)
        self.pages.addWidget(empty)
        self.page_list = QListWidget()
        self.page_list.setMinimumHeight(58)
        self.page_list.setAccessibleName("本次准备添加的扫描件")
        self.page_list.setAlternatingRowColors(True)
        self.page_list.setStyleSheet(
            "QListWidget{background:white;border:1px solid #C9DAD8;border-radius:8px;} QListWidget::item{padding:7px;} QListWidget::item:selected{background:#DDF2ED;color:#115348;}"
        )
        self.pages.addWidget(self.page_list)
        self.page_list.currentRowChanged.connect(self.refresh)
        box.addWidget(self.pages, 1)
        self.notice = label(
            "扫描和合并结果保存在输出目录下的「扫描原稿」。从列表移除会保留文件。", "note", wrap=True
        )
        self.notice.setToolTip(str(self.folder))
        box.addWidget(self.notice)
        foot = layout()
        foot.addWidget(button("关闭", self.reject, "flat"))
        foot.addStretch()
        self.use = button("加入工作台", self.accept, "primary", "ok")
        self.use.setEnabled(False)
        foot.addWidget(self.use)
        box.addLayout(foot)
        self.bundle.toggled.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        i = self.page_list.currentRow()
        n = len(self.paths)
        self.pages.setCurrentIndex(int(bool(n)))
        self.up.setEnabled(i > 0)
        self.down.setEnabled(0 <= i < n - 1)
        self.remove.setEnabled(0 <= i < n)
        allowed = n >= 2 and all(p.suffix.lower() in RASTER for p in self.paths)
        if not allowed:
            self.bundle.setChecked(False)
        self.bundle.setEnabled(allowed)
        self.use.setEnabled(bool(n))
        title = "合并并加入" if self.bundle.isChecked() else "加入工作台"
        self.use.setText(title + (f"  ({n})" if n else ""))

    def move_file(self, delta):
        i = self.page_list.currentRow()
        dst = i + delta
        if not 0 <= i < len(self.paths) or not 0 <= dst < len(self.paths):
            return
        self.paths.insert(dst, self.paths.pop(i))
        self.page_list.insertItem(dst, self.page_list.takeItem(i))
        self.page_list.setCurrentRow(dst)
        self.refresh()

    def remove_file(self):
        i = self.page_list.currentRow()
        if 0 <= i < len(self.paths):
            self.paths.pop(i)
            self.page_list.takeItem(i)
            self.refresh()

    def accept(self):
        if not self.paths:
            return
        if self.bundle.isChecked():
            single = SaveJob(
                self, merge_images, self.paths, self.folder, caption="正在合并为多页 TIFF…", steps=True
            ).run()
            if not single:
                return
            self.paths = [single]
        super().accept()

    def detect(self):
        device = SaveJob(self, status, caption="检测 Windows 扫描设备…").run()
        self.state.setText(device.message if device else "未能检测设备。可先导入已扫描的文件。")
        self.scan.setEnabled(bool(device and device.count))

    def add(self, path, detail):
        if path in self.paths:
            return
        self.paths.append(path)
        self.page_list.addItem(path.name + "      " + detail)
        self.page_list.item(self.page_list.count() - 1).setToolTip(str(path))
        self.page_list.setCurrentRow(len(self.paths) - 1)
        self.page_list.scrollToBottom()
        self.refresh()

    def files(self):
        from pathlib import Path

        paths, _ = QFileDialog.getOpenFileNames(
            self, "添加已扫描的文件", "", "扫描件 (*.pdf *.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp)"
        )
        for p in paths:
            self.add(Path(p), "已有文件")

    def capture(self):
        shot = SaveJob(
            self,
            acquire,
            self.folder,
            caption="请在 Windows 扫描窗口中选择设备、设置区域并开始扫描，或点取消返回。",
        ).run()
        if shot:
            self.add(shot.path, f"{shot.width} × {shot.height} px    {shot.pages} 页")
            self.notice.setText("已保存原稿。可继续扫描，完成后加入工作台，点击「检查并导出」进行离线识别。")


def scan_documents(window):
    dialog = ScannerDialog(window, window.output)
    dialog.detect()
    if dialog.exec() == QDialog.Accepted:
        window.sources.add_paths(dialog.paths)
    dialog.deleteLater()
