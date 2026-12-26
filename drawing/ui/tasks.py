# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""独立运行耗时的本机操作。取消时只结束本次只读子进程。"""

from __future__ import annotations

import multiprocessing
import os
import sys

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QProgressDialog


def _call(pipe, operation, args):
    for stream in ("stdout", "stderr"):
        if getattr(sys, stream) is None:
            setattr(sys, stream, open(os.devnull, "w", encoding="utf-8"))
    try:
        result = operation(*args)
        pipe.send((True, result))
    except Exception as exc:
        pipe.send((False, str(exc)[:750] or type(exc).__name__))
    finally:
        pipe.close()


class ReaderJob(QObject):
    completed = Signal(object)

    def __init__(self, parent, caption):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setInterval(75)
        self.timer.timeout.connect(self.poll)
        self.progress = QProgressDialog(caption, "取消", 0, 0, parent)
        self.progress.setWindowTitle("图纸出表")
        self.progress.setWindowModality(Qt.WindowModal)
        self.progress.setMinimumDuration(200)
        self.progress.canceled.connect(self.stop)
        self.process = None
        self.recv = None
        self.inactive = True
        self.caption = caption

    def start(self, operation, *args):
        if not self.inactive:
            return
        self.inactive = False
        context = multiprocessing.get_context("spawn")
        self.recv, child = context.Pipe(duplex=False)
        try:
            self.process = context.Process(target=_call, args=(child, operation, args), daemon=True)
            self.process.start()
        except Exception as exc:
            self.process = None
            self.stop()
            QMessageBox.warning(self.parent(), "无法启动", str(exc))
            return
        finally:
            child.close()
        self.progress.setLabelText(self.caption)
        self.progress.setValue(0)
        self.progress.show()
        self.timer.start()

    def poll(self):
        if self.inactive:
            return
        try:
            if self.recv.poll():
                ok, value = self.recv.recv()
            elif self.process.is_alive():
                return
            else:
                ok, value = False, "读取意外中止，请检查文件格式和内存。"
        except (EOFError, OSError, ValueError):
            ok, value = False, "无法获取本次处理结果。"
        self.stop()
        if ok:
            self.completed.emit(value)
        else:
            QMessageBox.warning(self.parent(), "未能完成", value)

    def stop(self):
        if self.inactive:
            return
        self.inactive = True
        self.timer.stop()
        self.progress.reset()
        self.progress.hide()
        if self.recv:
            self.recv.close()
        if self.process:
            self.process.join(timeout=0.12)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(timeout=1)
            if not self.process.is_alive():
                self.process.close()
        self.process = self.recv = None
