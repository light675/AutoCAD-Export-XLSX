# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""串行启动独立的图纸解析进程，以便取消大文件并按文件回收内存。"""

from __future__ import annotations

from multiprocessing import get_context
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from desktop_engine import ExportFolder, worker


class Jobs(QObject):
    started = Signal(int)
    progress = Signal(str)
    finished_file = Signal(int, object)
    finished = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setInterval(75)
        self.timer.timeout.connect(self.poll)
        self.active = False
        self.process = None
        self.connection = None
        self.stage = None
        self.index = 0

    def start(self, files, output: Path, project):
        if self.active or not files:
            return
        self.files = tuple(files)
        self.output = output
        self.project = project
        self.index = -1
        self.active = True
        self.advance()

    def advance(self):
        if not self.active:
            return
        self.index += 1
        if self.index == len(self.files):
            self.end(False)
            return
        self.started.emit(self.index)
        self.outcome = None
        try:
            self.stage = ExportFolder(self.output)
            context = get_context("spawn")
            self.connection, child = context.Pipe(duplex=False)
            try:
                self.process = context.Process(
                    target=worker,
                    args=(child, self.files[self.index], self.stage.path, self.project),
                    daemon=True,
                )
                self.process.start()
            finally:
                child.close()
        except Exception as exc:
            self.complete(f"无法创建输出目录或启动解析进程。{exc}")
            return
        self.timer.start()

    def poll(self):
        if not self.active or self.process is None:
            return
        # 先读进程状态。若在本次排空管道期间退出，下次再确认最终消息。
        alive = self.process.is_alive()
        try:
            while self.connection.poll():
                kind, content = self.connection.recv()
                if kind == "stage":
                    self.progress.emit(content)
                else:
                    self.outcome = content
        except (EOFError, BrokenPipeError, OSError):
            pass
        if alive:
            return
        if self.outcome is None:
            self.outcome = f"解析进程意外结束（{self.process.exitcode}）。请检查源图和剩余内存，尝试单独导出。"
        self.complete(self.outcome)

    def complete(self, outcome):
        self.timer.stop()
        if not isinstance(outcome, str):
            try:
                self.stage.finish(outcome)
            except OSError as exc:
                outcome = f"导出结果无法写入指定位置，请检查权限或磁盘空间。{exc}"
        self.cleanup()
        self.finished_file.emit(self.index, outcome)
        QTimer.singleShot(0, self.advance)

    def cleanup(self):
        if self.process is not None:
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(3)
            if not self.process.is_alive():
                self.process.close()
            self.process = None
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self.stage is not None:
            self.stage.close()
            self.stage = None

    def end(self, cancelled):
        self.timer.stop()
        self.active = False
        self.cleanup()
        self.finished.emit(cancelled)

    def cancel(self):
        if self.active:
            self.end(True)
