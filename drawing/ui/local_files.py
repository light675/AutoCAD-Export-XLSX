# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可选离线推理文件与可取消任务。所有下载均由明确操作触发。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QProgressBar, QWidget

from desktop_style import button, field, label, layout
from drawing.naming.offline_assets import RESOURCES, Cancelled, default_dir, prepare, present
from drawing.naming.provider import ProviderError


class _Worker(QThread):
    progress = Signal(str, int, int)

    def __init__(self, owner, operation, args):
        super().__init__(owner)
        self.operation = operation
        self.args = args
        self.output = None
        self.error = ""

    def run(self):
        try:
            self.output = self.operation(
                *self.args, progress=self.progress.emit, cancel=self.isInterruptionRequested
            )
        except Cancelled:
            return
        except ProviderError as exc:
            self.error = str(exc)
        except OSError:
            self.error = "模型组件无法读写或启动，请检查目录是否可用、剩余空间及系统兼容性。"
        except Exception:
            self.error = "无法完成离线任务，请确认两个官方文件完整，或改用已配置的服务。"


class Operation(QDialog):
    """在用户取消时先停止本次 I/O 或推理，等子进程退出后再关闭对话框。"""

    def __init__(self, parent, title, operation, *args):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(445)
        self.worker = _Worker(self, operation, args)
        self.worker.progress.connect(self.update_progress)
        self.worker.finished.connect(self.complete)
        self.cancelled = False
        outer = layout(self, vertical=True, margin=18)
        outer.addWidget(label(title, "lead"))
        self.info = label("正在准备…", "detail", wrap=True)
        outer.addWidget(self.info)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        outer.addWidget(self.progress)
        self.cancel = button("取消", self.reject, "flat")
        outer.addWidget(self.cancel, 0, Qt.AlignRight)

    def run(self):
        self.worker.start()
        try:
            self.exec()
        finally:
            self.worker.requestInterruption()
            self.worker.wait()
        if not self.cancelled and self.worker.error:
            QMessageBox.warning(self.parent(), "离线任务未完成", self.worker.error)
        output = None if self.cancelled else self.worker.output
        self.deleteLater()
        return output

    def update_progress(self, title, current, total):
        if self.cancelled:
            return
        self.info.setText(title)
        if total < 1000:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, total)
            self.progress.setValue(current)

    def reject(self):
        if self.worker.isRunning():
            self.cancelled = True
            self.worker.requestInterruption()
            self.cancel.setEnabled(False)
            self.info.setText("正在停止处理并清理临时文件…")
            return
        super().reject()

    def complete(self):
        self.done(QDialog.Rejected if self.cancelled else QDialog.Accepted)


class LocalFiles(QWidget):
    changed = Signal()

    def __init__(self, parent, folder=None):
        super().__init__(parent)
        self.folder = Path(folder) if folder else default_dir()
        outer = layout(self, vertical=True, gap=7)
        bar = layout(gap=6)
        self.path = field("离线补名目录", 2048)
        self.path.setReadOnly(True)
        self.path.setClearButtonEnabled(False)
        bar.addWidget(self.path, 1)
        bar.addWidget(button("选择目录", self.choose, "flat", "folder"))
        outer.addLayout(bar)
        actions = layout()
        self.state = label("", "detail", wrap=True)
        actions.addWidget(self.state, 1)
        self.download = button("下载并校验", self.install, "", "folder")
        actions.addWidget(self.download)
        outer.addLayout(actions)
        outer.addWidget(
            label(
                "在本机 CPU 上运行 Qwen3 0.6B。无板件或相关工艺线索、名称互相冲突的行将跳过。每批最多 12 行。",
                "note",
                wrap=True,
            )
        )
        self.refresh()

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "选择保存 GGUF 和原始 ZIP 的目录", str(self.folder))
        if folder:
            self.folder = Path(folder)
            self.refresh()

    def refresh(self):
        self.path.setText(str(self.folder))
        self.path.setToolTip(str(self.folder))
        self.ready = present(self.folder)
        self.state.setText(
            "已找到模型文件，每次运行前校验。"
            if self.ready
            else "尚未准备好。可直接放入官方文件或下载约 636 MiB。"
        )
        self.download.setVisible(not self.ready)
        self.changed.emit()

    def install(self):
        files = "\n".join(r.name for r in RESOURCES)
        message = (
            "将连接 GitHub 和 Hugging Face 下载以下官方文件，预计最多 636 MiB。\n"
            + files
            + "\n\n保存到 "
            + str(self.folder)
            + "\n\n不发送图纸或表格。完成校验后可离线使用，已有同名文件会保留。继续下载？"
        )
        if (
            QMessageBox.question(
                self, "准备本机补名模型", message, QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            != QMessageBox.Yes
        ):
            return
        Operation(self, "下载与校验离线组件", prepare, self.folder).run()
        self.refresh()
