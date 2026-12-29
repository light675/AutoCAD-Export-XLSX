# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""将副本写入和回读放入独立线程，写入完成前不强制中断。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QDialog, QMessageBox, QProgressBar

from desktop_style import label, layout


class _Writer(QThread):
    progress = Signal(str)

    def __init__(self, parent, func, args, steps):
        super().__init__(parent)
        self.steps = steps
        self.func = func
        self.args = args
        self.result = None
        self.error = ""

    def run(self):
        try:
            kwargs = {"progress": self.progress.emit} if self.steps else {}
            self.result = self.func(*self.args, **kwargs)
        except OSError:
            self.error = "无法读写文件。请检查文件是否被占用，以及目录权限。"
        except ValueError as exc:
            self.error = str(exc)[:550]
        except Exception as exc:
            self.error = f"保存或回读失败（{type(exc).__name__}）。请检查输入格式与目录。"


class SaveJob(QDialog):
    def __init__(self, owner, func, *args, caption="正在保存并核对副本…", steps=False, failure="未能保存"):
        super().__init__(owner)
        self.failure = failure
        self.setWindowTitle("图纸出表")
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self.setMinimumWidth(350)
        box = layout(self, vertical=True, margin=18)
        hint = label(caption, "lead", wrap=True)
        box.addWidget(hint)
        busy = QProgressBar()
        busy.setRange(0, 0)
        box.addWidget(busy)
        self.job = _Writer(self, func, args, steps)
        self.job.progress.connect(hint.setText)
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
            QMessageBox.warning(self.parent(), self.failure, self.job.error)
        self.deleteLater()
        return self.job.result
