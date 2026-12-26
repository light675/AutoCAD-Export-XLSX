# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""本机外部读取器。隐藏窗口、限制时长，避免向子进程传递服务凭证。"""

from __future__ import annotations

import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def _isolated_library_path():
    """PyInstaller 会设置 DLL 搜索目录。让单独安装的 CAD 软件加载自己的库。"""
    bundled = getattr(sys, "_MEIPASS", None)
    if sys.platform != "win32" or not bundled:
        yield
        return
    import ctypes

    set_dir = ctypes.windll.kernel32.SetDllDirectoryW
    set_dir(None)
    try:
        yield
    finally:
        set_dir(str(bundled))


def run_hidden(args: list, folder: Path, timeout: int) -> int:
    if sys.platform != "win32":
        raise OSError("需要 Windows 版 DWG 读取器。")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("CAD_EXPORT_", "OPENAI_", "ANTHROPIC_", "PYTHON", "QT_", "QML_"))
    }
    env.update(TEMP=str(folder), TMP=str(folder))
    with _isolated_library_path():
        process = subprocess.Popen(
            [str(v) for v in args],
            cwd=folder,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    try:
        return process.wait(timeout)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(10)
