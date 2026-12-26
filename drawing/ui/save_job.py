# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""将副本写入和回读放入独立线程，写入完成前不强制中断。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import QDialog, QMessageBox, QProgressBar

from desktop_style import label, layout


class _Writer(QThread):
    def __init__(self, parent, func, args):
        super().__init__(parent)
        self.func = func
        self.args = args
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = self.func(*self.args)
        except (OSError, ValueError) as exc:
            self.error = str(exc)[:550]
        except Exception as exc:
            self.error = f"保存或回读失败（{type(exc).__name__}）。请检查输入格式与目录。"


class SaveJob(QDialog):
    def __init__(self, owner, func, *args):
        super().__init__(owner)
        self.setWindowTitle("图纸出表")
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self.setMinimumWidth(350)
        box = layout(self, vertical=True, margin=18)
        box.addWidget(label("正在保存并核对副本…", "lead"))
        busy = QProgressBar()
        busy.setRange(0, 0)
        box.addWidget(busy)
        self.job = _Writer(self, func, args)
        self.job.finished.connect(self.accept)

    def reject(self):
        if not self.job.isRunning():
            super().reject()

    def run(self):
        self.job.start()
        try:
            self.exec()
        finally:
            self.job.wait()
        if self.job.error:
            QMessageBox.warning(self.parent(), "未能保存", self.job.error)
        self.deleteLater()
        return self.job.result
