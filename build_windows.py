# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在全新的目录内制作 Windows x64 便携包并自检。不会遍历或复制用户项目数据。"""

from __future__ import annotations

import argparse
import hashlib
import json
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
from drawing.manual import GUIDES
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
    "python-docx",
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
    # MCP 运行时使用固定的 wheel 清单，连同间接依赖一并附上许可。
    mcp_packages = tuple(
        line.split("==", 1)[0]
        for line in (ROOT / "requirements-mcp.txt").read_text(encoding="utf-8").splitlines()
        if "==" in line and not line.startswith("#")
    )
    packages = tuple(dict.fromkeys((*LICENSE_PACKAGES, *mcp_packages)))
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
    version_info(work / "version.txt", APP_TITLE, "智能图纸解析 · 木作出图与报价", "CAD-Export")
    version_info(work / "mcp-version.txt", APP_TITLE + "MCP", "图纸出表 · 本机 MCP 服务", "CAD-Export-MCP")


def version_info(path, name, description, internal):
    version = tuple(map(int, VERSION.split("."))) + (0,)
    path.write_text(
        f"""
VSVersionInfo(
  ffi=FixedFileInfo(filevers={version}, prodvers={version}, mask=0x3f, flags=0, OS=0x40004,
        fileType=1, subtype=0, date=(0,0)),
  kids=[
    StringFileInfo([StringTable('080404b0', [
        StringStruct('CompanyName','light675'),
        StringStruct('FileDescription','{description}'),
        StringStruct('FileVersion','{VERSION}'),
        StringStruct('InternalName','{internal}'),
        StringStruct('OriginalFilename','{name}.exe'),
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
        if not k.upper().startswith((
            "PYTHON", "QT_", "QML", "CONDA", "CAD_EXPORT_", "DEEPSEEK_", "OPENAI_",
            "ANTHROPIC_", "JIEPAI_",
        ))
    }
    windows = os.environ["SystemRoot"]
    env["PATH"] = os.pathsep.join((windows, str(Path(windows) / "System32")))
    return env


def freeze(output):
    work = output / "build"
    work.mkdir()
    branding(work)
    src = assets.model_dir().resolve()
    for filename, digest in assets.CHECKSUMS.items():
        source = src / filename
        if not source.is_file() or sha256(source) != digest:
            raise ValueError(f"模型 {filename} 缺失或不匹配。请先运行 prepare_ocr.py。")
    env = clean_environment()
    env["PATH"] = os.pathsep.join((str(Path(sys.executable).parent), sys.base_prefix, env["PATH"]))
    env.update(
        PYTHONUTF8="1",
        CAD_BUILD_WORK=str(work),
        CAD_BUILD_MODELS=str(src),
        CAD_BUILD_FILES=";".join(assets.CHECKSUMS),
    )
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--workpath",
        str(work),
        "--distpath",
        str(output / "dist"),
        "--log-level",
        "WARN",
        str(RESOURCES / "app.spec"),
    ]
    subprocess.run(command, check=True, cwd=ROOT, env=env)
    app = output / "dist" / APP_TITLE
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / name, app / name)
    for guide in GUIDES:
        target = app / guide.output
        target.parent.mkdir(parents=True, exist_ok=True)
        copy_text(ROOT / guide.source, target)
    from drawing.millwork.fields import template
    from drawing.millwork.form import WORD_TEMPLATE, load_form, save_form

    form = save_form(template(), app / WORD_TEMPLATE)
    if load_form(form) != template():
        raise ValueError("空白需求书回读失败。")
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
    from drawing.millwork.fields import template
    from drawing.millwork.form import WORD_TEMPLATE, load_form

    if load_form(app / WORD_TEMPLATE) != template():
        raise ValueError("需求书包含非空资料，停止打包。")
    for guide in GUIDES:
        if (app / guide.output).read_text(encoding="utf-8-sig") != (ROOT / guide.source).read_text(
            encoding="utf-8-sig"
        ):
            raise ValueError(guide.title + "没有同步到发行目录。")
    with ZipFile(output / ARCHIVE, "x", ZIP_DEFLATED, compresslevel=7) as zip_file:
        for path in sorted(app.rglob("*")):
            if not path.is_file():
                continue
            if (
                (
                    path.suffix.lower() in {".doc", ".docx", ".docm"}
                    and path
                    not in (app / WORD_TEMPLATE, app / "_internal" / "docx" / "templates" / "default.docx")
                )
                or path.suffix.lower()
                in {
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
                }
                or (path.name.lower() in {"company.json", "quote_config.json"})
            ):
                raise ValueError(f"发行包不应包含数据文件 {path}")
            zip_file.write(path, path.relative_to(app.parent))
    with ZipFile(output / ARCHIVE) as zip_file:
        bad = zip_file.testzip()
        if bad is not None:
            raise ValueError(f"ZIP 校验失败 {bad}")
    return output / ARCHIVE


async def verify_stdio(app, root, env):
    """用官方客户端启动单独的控制台程序。校验初始化、只读范围和需求模板。"""
    import mcp

    params = mcp.StdioServerParameters(
        command=str(app / (APP_TITLE + "MCP.exe")),
        args=["--mcp", "--workspace", str(root)],
        cwd=root,
        env={key: env[key] for key in ("TEMP", "TMP", "SYSTEMROOT", "WINDIR", "PATH") if key in env},
    )
    async with mcp.Client(params, read_timeout_seconds=45) as client:
        status = await client.call_tool("cad_status", {})
        info = status.structured_content
        if (
            status.is_error or not info or info["version"] != VERSION
            or any(info.get(k) is not False for k in ("write", "dwg_allowed", "share_details"))
        ):
            raise RuntimeError("MCP 只读启动状态异常。")
        tools = (await client.list_tools()).tools
        available = {t.name for t in tools}
        allowed = {
            "cad_status", "check_brief", "check_cabinet", "compare_revisions", "inspect_cad",
            "list_inputs", "millwork_fields", "parse_document", "preview_brief_text", "preview_names",
        }
        if available != allowed or any(
            not t.annotations or t.annotations.read_only_hint is not True for t in tools
        ):
            raise RuntimeError("MCP 默认权限或工具注册异常。")
        reply = await client.call_tool("check_brief", {"brief": {}})
        if reply.is_error or reply.structured_content.get("ready_for_sample") is not False:
            raise RuntimeError("MCP 未能检查缺失的字段。")
        print(f"MCP stdio {len(available)} 项只读工具通过初始化检查")


def check_features(features):
    expected = {
        "studio_modes": ["draw", "review", "complete"],
        "studio_proof_pieces": 4,
        "studio_design_pieces": 14,
        "studio_added_dimensions": 4,
        "studio_originals_unchanged": True,
        "full_delivery_approved": False,
        "source_unchanged": True,
        "manual_chapters": len(GUIDES),
    }
    for key, value in expected.items():
        if type(features.get(key)) is not type(value) or features[key] != value:
            raise RuntimeError(f"桌面功能自检不符合预期（{key}）。")


def main():
    import asyncio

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
        asyncio.run(verify_stdio(app, Path(tmp), env))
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
                features = json.loads((target / "features.json").read_text(encoding="utf-8"))
                check_features(features)
                print(json.dumps(features, ensure_ascii=False, indent=2))
    artifacts.append(package(app, output))
    from drawing.millwork.form import WORD_TEMPLATE

    blank = output / "Millwork-Brief-zh-CN.docx"
    shutil.copyfile(app / WORD_TEMPLATE, blank)
    if sha256(blank) != sha256(app / WORD_TEMPLATE):
        raise ValueError("空白 Word 需求书与便携包内版本不一致。")
    artifacts.append(blank)
    sums = "".join(f"{sha256(path)}  {path.name}\n" for path in artifacts)
    (output / "SHA256SUMS.txt").write_text(sums, encoding="utf-8", newline="\n")
    print(sums)


if __name__ == "__main__":
    main()
