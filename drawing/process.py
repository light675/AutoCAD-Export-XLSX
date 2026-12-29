# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""本机外部读取器。隐藏窗口、限制时长，避免向子进程传递服务凭证。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


def _finish_cad_work(temp):
    """Core Console 有时退出后仍短暂占用 profile/Temp。仅允许当次临时目录的空壳。"""
    root = Path(temp.name)
    profile = root / "profile"
    locked = profile / "Temp"

    def cleanup_error(operation, name, error):
        path = Path(name)
        number = getattr(error, "winerror", None)
        if operation is os.rmdir:
            if path == locked and number == 32:
                return
            if path in (root, profile) and number == 145:  # 上一级目录尚非空
                return
        raise error

    try:
        temp.cleanup()
    except PermissionError as exc:
        if getattr(exc, "winerror", None) != 32 or Path(exc.filename or "") != locked:
            raise
        for delay in (0.05, 0.15, 0.4):
            time.sleep(delay)
            # 即使 Temp 正被占用也继续清理同级图纸、脚本及测量数据。
            shutil.rmtree(root, onexc=cleanup_error)
            if not root.exists():
                return
        # 不忽略文件占用、权限变更、重解析点或其他遗留内容。
        for directory, expected in ((root, {profile}), (profile, {locked}), (locked, set())):
            if directory.is_symlink() or directory.is_junction() or set(directory.iterdir()) != expected:
                raise


@contextmanager
def cad_workspace(prefix):
    temp = tempfile.TemporaryDirectory(prefix=prefix)
    try:
        yield Path(temp.name)
    finally:
        _finish_cad_work(temp)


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
        if not k.upper().startswith(("CAD_EXPORT_", "DEEPSEEK_", "OPENAI_", "ANTHROPIC_", "PYTHON", "QT_", "QML_", "JIEPAI_"))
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
