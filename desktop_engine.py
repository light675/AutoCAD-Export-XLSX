# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""每个文件在单独进程里处理，成功后再将结果目录交给用户。"""

from __future__ import annotations

import os
import sys
import tempfile

from drawing.pipeline import ExportFolder as ExportFolder
from drawing.pipeline import export_to_stage as export_to_stage
from drawing.pipeline import sample_drawing as sample_drawing


def worker(connection, source, folder, project):
    """只向主进程返回进度、预览和错误消息，避免把整个图纸对象传出进程。"""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    try:

        def progress(message):
            connection.send(("stage", message))

        progress("启动图纸解析器")
        # 临时 XML 也保存在本次工作目录中，意外停止时由父进程一并清理。
        with tempfile.TemporaryDirectory(dir=folder, prefix=".writing-") as scratch:
            tempfile.tempdir = scratch
            result = export_to_stage(source, folder, project, progress, with_locator=True)
        connection.send(("done", result))
    except MemoryError:
        connection.send(("error", "内存不足，请关闭占用内存较多的程序，或在 CAD 中拆分图纸。"))
    except PermissionError as exc:
        connection.send(("error", f"无法读取或写入文件。请检查权限、文件占用和输出位置。{exc}"))
    except Exception as exc:
        connection.send(("error", str(exc)[:1000] or type(exc).__name__))
    finally:
        connection.close()
