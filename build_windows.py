# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在全新的目录内制作 Windows x64 便携包并自检。不会遍历或复制用户项目数据。"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from desktop_models import APP_TITLE, VERSION
from drawing.scans import assets

ROOT = Path(__file__).resolve().parent
RESOURCES = ROOT / "windows"
QT_VERSION = "6.10.1"
ARCHIVE = f"CAD-Export-Windows-x64-v{VERSION}.zip"
LICENSE_PACKAGES = (
    "ezdxf",
    "numpy",
    "openpyxl",
    "et-xmlfile",
    "pillow",
    "fonttools",
    "pyparsing",
    "typing_extensions",
    "packaging",
    "pyinstaller",
    "pyinstaller-hooks-contrib",
    "lxml",
    "defusedxml",
    "reportlab",
    "charset-normalizer",
)
SCAN_PACKAGES = ("onnxruntime", "opencv-python-headless", "pypdfium2", "flatbuffers", "protobuf")


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def collect_licenses(folder, *, include_scans=False):
    folder.mkdir()
    for name in ("LGPL-3.0.txt", "GPL-3.0.txt", "qt-sources.sha256"):
        shutil.copyfile(RESOURCES / name, folder / name)
    copy_text(RESOURCES / "third-party.txt", folder / "第三方声明.txt")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", folder / f"Python-{platform.python_version()}.txt")
    packages = LICENSE_PACKAGES
    if include_scans:
        packages += SCAN_PACKAGES
        models = folder / f"PP-OCR-RapidOCR-{assets.EDITION}"
        models.mkdir()
        for filename, digest in assets.LICENSES.items():
            source = assets.model_dir() / filename
            if sha256(source) != digest:
                raise ValueError(f"{filename} 不匹配。请重新运行 prepare_ocr.py。")
            shutil.copyfile(source, models / filename)
    for name in packages:
        dist = metadata.distribution(name)
        dest = folder / f"{name}-{dist.version}"
        for f in dist.files or ():
            # PDFium 的依赖许可包含 .md 等文件。ONNX Runtime 把声明放在包内。
            if f.parts[0].endswith(".dist-info"):
                if not any(k in str(f).lower() for k in ("license", "licence", "copying", "notice")):
                    continue
            elif str(f) not in {
                "onnxruntime/LICENSE",
                "onnxruntime/ThirdPartyNotices.txt",
                "reportlab/fonts/bitstream-vera-license.txt",
            }:
                continue
            target = dest.joinpath(*f.parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dist.locate_file(f), target)
        if not dest.exists():
            raise FileNotFoundError(f"缺少 {name} 的许可文本。请使用 requirements-build.txt 中的 wheel。")


def copy_text(source, dest):
    dest.write_text(source.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")


def qt_sources(source_dir, output):
    """只接受随项目列出、并经官方 SHA-256 校验的 Qt 源码归档。"""
    manifest = RESOURCES / "qt-sources.sha256"
    entries = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, url = line.split()
        path = source_dir / url.rsplit("/", 1)[-1]
        if not path.is_file() or sha256(path) != expected:
            raise ValueError(f"源码归档缺失或不匹配 {path}")
        entries.append(path)
    archive = output / f"Qt-sources-{QT_VERSION}.zip"
    with ZipFile(archive, "x") as bundle:
        for item in [*entries, manifest, RESOURCES / "LGPL-3.0.txt", RESOURCES / "GPL-3.0.txt"]:
            bundle.write(item, item.name)
    return archive


def branding(work):
    from PIL import Image
    from PySide6.QtWidgets import QApplication

    from desktop_visuals import brand

    app = QApplication([])
    if not brand(256).save(str(work / "icon.png")):
        raise RuntimeError("程序图标生成失败")
    with Image.open(work / "icon.png") as image:
        image.save(work / "icon.ico", sizes=[(size, size) for size in (16, 24, 32, 48, 64, 128, 256)])
    app.quit()
    version = tuple(map(int, VERSION.split("."))) + (0,)
    (work / "version.txt").write_text(
        f"""
VSVersionInfo(
  ffi=FixedFileInfo(filevers={version}, prodvers={version}, mask=0x3f, flags=0, OS=0x40004,
        fileType=1, subtype=0, date=(0,0)),
  kids=[
    StringFileInfo([StringTable('080404b0', [
        StringStruct('CompanyName','light675'),
        StringStruct('FileDescription','DXF 图纸转 Excel · 本机核查与报价'),
        StringStruct('FileVersion','{VERSION}'),
        StringStruct('InternalName','CAD-Export'),
        StringStruct('OriginalFilename','{APP_TITLE}.exe'),
        StringStruct('ProductName','{APP_TITLE}'),
        StringStruct('ProductVersion','{VERSION}'),
        StringStruct('LegalCopyright','Copyright 2026 light675')
    ])]),
    VarFileInfo([VarStruct('Translation',[2052,1200])])
  ])
""",
        encoding="utf-8",
    )


def clean_environment():
    # 只允许当前解释器和 Windows 的基础路径。避免把 PATH 中其他软件的 Qt / ICU DLL 打入发行包。
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("PYTHON", "QT_", "QML", "CONDA", "CAD_EXPORT_"))
    }
    windows = os.environ["SystemRoot"]
    env["PATH"] = os.pathsep.join((windows, str(Path(windows) / "System32")))
    return env


def freeze(output):
    work = output / "build"
    work.mkdir()
    branding(work)
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--windowed",
        "--noupx",
        "--name",
        APP_TITLE,
        "--icon",
        str(work / "icon.ico"),
        "--version-file",
        str(work / "version.txt"),
        "--workpath",
        str(work),
        "--specpath",
        str(work),
        "--distpath",
        str(output / "dist"),
        "--log-level",
        "WARN",
    ]
    for name in (
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtWebEngineCore",
        "matplotlib",
        "scipy",
        "pandas",
        "IPython",
        "tkinter",
        "pytest",
        "torch",
    ):
        command.extend(("--exclude-module", name))
    for filename, digest in assets.CHECKSUMS.items():
        source = assets.model_dir().resolve() / filename
        if not source.is_file() or sha256(source) != digest:
            raise ValueError(f"模型 {filename} 缺失或不匹配。请先运行 prepare_ocr.py。")
        command.extend(("--add-data", f"{source}:ocr_models"))
    for lib in ("onnxruntime", "pypdfium2_raw"):
        command.extend(("--collect-binaries", lib))
    command.extend(("--collect-data", "pypdfium2_raw"))
    env = clean_environment()
    env["PATH"] = os.pathsep.join((str(Path(sys.executable).parent), sys.base_prefix, env["PATH"]))
    env["PYTHONUTF8"] = "1"
    subprocess.run([*command, str(ROOT / "desktop_app.py")], check=True, cwd=ROOT, env=env)
    app = output / "dist" / APP_TITLE
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / name, app / name)
    copy_text(RESOURCES / "guide.txt", app / "使用说明.txt")
    collect_licenses(app / "第三方许可", include_scans=True)
    internal = app / "_internal"
    # OpenCV 的视频插件与图片处理无关，避免附带视频编解码器。
    for dll in internal.rglob("opencv_videoio_ffmpeg*.dll"):
        dll.unlink()
    for filename, digest in assets.CHECKSUMS.items():
        if sha256(internal / "ocr_models" / filename) != digest:
            raise RuntimeError(f"包内模型 {filename} 校验失败。")
    return app


def package(app, output):
    with ZipFile(output / ARCHIVE, "x", ZIP_DEFLATED, compresslevel=7) as zip_file:
        for path in sorted(app.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix.lower() in {
                ".dwg",
                ".dxf",
                ".dwf",
                ".dwfx",
                ".xlsx",
                ".xls",
                ".csv",
                ".pdf",
                ".bak",
                ".xlsm",
                ".tif",
                ".tiff",
                ".key",
                ".token",
                ".pem",
                ".env",
                ".gguf",
            } or (path.name.lower() in {"company.json", "quote_config.json"}):
                raise ValueError(f"发行包不应包含数据文件 {path}")
            zip_file.write(path, path.relative_to(app.parent))
    with ZipFile(output / ARCHIVE) as zip_file:
        bad = zip_file.testzip()
        if bad is not None:
            raise ValueError(f"ZIP 校验失败 {bad}")
    return output / ARCHIVE


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", required=True, type=Path, help="新目录，不会覆盖已有构建")
    p.add_argument("--qt-sources", type=Path, help="按 windows/qt-sources.sha256 下载的官方归档目录")
    options = p.parse_args()
    if (
        sys.platform != "win32"
        or platform.machine().lower() not in ("amd64", "x86_64")
        or sys.maxsize < 2**32
    ):
        p.error("请在 Windows x64 上运行")
    for package_name in ("PySide6-Essentials", "shiboken6"):
        if metadata.version(package_name) != QT_VERSION:
            p.error(f"请安装 {package_name}=={QT_VERSION}，确保与分发的源码及许可一致")
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    artifacts = []
    if options.qt_sources:
        artifacts.append(qt_sources(options.qt_sources.resolve(), output))
    app = freeze(output)
    # 使用独立进程和临时目录，验证 GUI、Qt 插件、多进程、DXF、Logo 和 XLSX。
    env = clean_environment()
    with tempfile.TemporaryDirectory(prefix="自检 ", dir=output) as tmp:
        for flag, name in (("--self-test", "核验"), ("--feature-test", "功能核验")):
            target = Path(tmp) / name
            result = subprocess.run(
                [str(app / f"{APP_TITLE}.exe"), flag, str(target)],
                env=env,
                cwd=tmp,
                timeout=180,
            )
            if result.returncode:
                error = target / "error.txt"
                details = error.read_text(encoding="utf-8") if error.is_file() else ""
                raise RuntimeError(f"{flag} 未通过，退出码 {result.returncode}。{details}")
            if flag == "--feature-test":
                print((target / "features.json").read_text(encoding="utf-8"))
    artifacts.append(package(app, output))
    sums = "".join(f"{sha256(path)}  {path.name}\n" for path in artifacts)
    (output / "SHA256SUMS.txt").write_text(sums, encoding="utf-8", newline="\n")
    print(sums)


if __name__ == "__main__":
    main()
