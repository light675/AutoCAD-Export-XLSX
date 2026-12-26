# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""共享一份解释器、Qt、OCR 模型和运行库。GUI 与 MCP 分别使用窗口和控制台引导程序。"""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata

root = Path(SPECPATH).parent
work = Path(os.environ["CAD_BUILD_WORK"])
models = Path(os.environ["CAD_BUILD_MODELS"])
title = "图纸出表"

datas = [(str(models / name), "ocr_models") for name in os.environ["CAD_BUILD_FILES"].split(";")]
for pkg in ("pypdfium2_raw", "jsonschema_specifications", "docx"):
    datas += collect_data_files(pkg)
for dist in ("mcp", "mcp-types", "pydantic", "jsonschema", "opentelemetry-api"):
    datas += copy_metadata(dist)
binaries = collect_dynamic_libs("onnxruntime") + collect_dynamic_libs("pypdfium2_raw")
excluded = [
    "PyQt5", "PyQt6", "PySide2", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore",
    "matplotlib", "scipy", "pandas", "IPython", "tkinter", "pytest", "torch",
]
a = Analysis(
    [str(root / "desktop_app.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    excludes=excluded,
)
pyz = PYZ(a.pure)


def entry(name, console):
    return EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=name,
        upx=False,
        strip=False,
        console=console,
        version=str(work / ("mcp-version.txt" if console else "version.txt")),
        icon=[str(work / "icon.ico")],
    )


desktop = entry(title, False)
stdio = entry(title + "MCP", True)
coll = COLLECT(desktop, stdio, a.binaries, a.datas, strip=False, upx=False, name=title)
