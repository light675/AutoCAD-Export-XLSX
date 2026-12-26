# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""DWG 只读导入。转换器仅看到独立目录内的定名副本，绝不连接交互式 AutoCAD。"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .process import run_hidden

CAD_FILES = frozenset({".dxf", ".dwg"})
_CORE = "accoreconsole.exe"
_ODA = "odafileconverter.exe"
# 脚本不包含路径、图纸文字或模型输出。结果始终是临时目录中的 ASCII DXF。
_READ_SCRIPT = b"_.DXFOUT\r\nresult.dxf\r\n16\r\n"


@dataclass(frozen=True)
class Converter:
    program: Path

    @property
    def name(self):
        return "AutoCAD Core Console" if self.program.name.lower() == _CORE else "ODA File Converter"


def _registry():
    if sys.platform != "win32":
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Autodesk\AutoCAD") as root:
            versions = sorted(
                (winreg.EnumKey(root, i) for i in range(winreg.QueryInfoKey(root)[0])), reverse=True
            )
            for version in versions:
                if not re.fullmatch(r"R\d{2}\.\d+", version):
                    continue
                with winreg.OpenKey(root, version) as installed:
                    for i in range(winreg.QueryInfoKey(installed)[0]):
                        name = winreg.EnumKey(installed, i)
                        if not name.startswith("ACAD-"):
                            continue
                        try:
                            with winreg.OpenKey(installed, name) as product:
                                folder = winreg.QueryValueEx(product, "AcadLocation")[0]
                            yield Path(folder) / _CORE
                        except (OSError, TypeError):
                            continue
    except OSError:
        return


def detect() -> Converter | None:
    """显式指定转换器或从已安装产品中查找，禁止从图纸目录和 PATH 搜索程序。"""
    override = os.getenv("CAD_EXPORT_DWG_CONVERTER", "").strip().strip('"')
    if override:
        path = Path(override)
        if not path.is_absolute() or path.name.lower() not in (_CORE, _ODA) or not path.is_file():
            raise ValueError(
                "CAD_EXPORT_DWG_CONVERTER 应为本机已安装的 accoreconsole.exe 或 ODAFileConverter.exe 绝对路径。"
            )
        return Converter(path)
    for path in _registry():
        if path.is_absolute() and path.is_file():
            return Converter(path)
    if sys.platform == "win32":
        base = Path(os.getenv("ProgramFiles", "C:/Program Files")) / "ODA"
        for path in sorted(base.glob("ODAFileConverter*/ODAFileConverter.exe"), reverse=True):
            if path.is_file():
                return Converter(path)
    return None


def status() -> str:
    try:
        tool = detect()
    except (ValueError, OSError):
        return ""
    return tool.name if tool else ""


def _convert(tool: Converter, folder: Path, copy: Path) -> Path:
    if tool.program.name.lower() == _CORE:
        script = folder / "read.scr"
        script.write_bytes(_READ_SCRIPT)
        profile = folder / "profile"
        profile.mkdir()
        command = [
            tool.program,
            "/i",
            copy,
            "/s",
            script,
            "/readonly",
            "/isolate",
            "CadExport" + folder.name[-8:],
            profile,
        ]
        result = folder / "result.dxf"
    elif tool.program.name.lower() == _ODA:
        target = folder / "converted"
        target.mkdir()
        command = [tool.program, copy.parent, target, "ACAD2018", "DXF", "0", "0", "*.dwg"]
        result = target / "model.dxf"
    else:
        raise ValueError("不支持此 DWG 读取器。")
    try:
        code = run_hidden(command, folder, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("DWG 读取超时，请检查是否需要授权或修复图形，也可以另存 DXF。") from exc
    except OSError as exc:
        raise ValueError(f"无法启动 {tool.name}。请检查安装路径和使用权限。") from exc
    if code or not result.is_file() or result.is_symlink() or not 48 <= result.stat().st_size <= 1024**3:
        raise ValueError(
            f"{tool.name} 未输出可读的临时 DXF。请核对授权、文件版本及是否需要密码，或从 CAD 手动另存 DXF。"
        )
    with result.open("rb") as f:
        if b"SECTION" not in f.read(4096).upper():
            raise ValueError("DWG 转换输出缺少 DXF 数据段。请用 CAD 另存为 DXF。")
    return result


def _fingerprint(path: Path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


@contextmanager
def copy_as_dxf(path: Path):
    source = Path(path)
    with source.open("rb") as f:
        if not re.fullmatch(rb"AC10[0-9]{2}", f.read(6)):
            raise ValueError("DWG 文件头无效。请使用实际 DWG 原图，修改后缀不能转换文件。")
    tool = detect()
    if not tool:
        raise ValueError(
            "读取 DWG 需要本机 AutoCAD Core Console 或 ODA File Converter。也可在 CAD 中另存 DXF 后直接导入。"
        )
    with tempfile.TemporaryDirectory(prefix="cad-read-") as folder:
        folder = Path(folder).resolve()
        incoming = folder / "input"
        incoming.mkdir()
        copy = incoming / "model.dwg"
        shutil.copyfile(source, copy)
        digest = _fingerprint(copy)
        result = _convert(tool, folder, copy)
        if digest != _fingerprint(source):
            raise ValueError("读取期间原 DWG 已发生变化，请重新解析。")
        yield result, tool.name
