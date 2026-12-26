# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从 Windows WIA 采集纸质图。仅在用户打开设备面板后枚举，设备选择与扫描均由用户操作。"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from drawing.files import publish_copy

from .pages import MAX_INPUT_PIXELS

SCANNER = 1
MAXIMIZE_QUALITY = 131072
# 使用系统 WIA 自动化库定义的 TIFF 标识。部分驱动会自行选择 BMP、JPEG 或 PNG。
TIFF = "{B96B3CB1-0728-11D3-9D7B-0000F81EF32E}"
SUPPORTED = {"TIFF": ".tif", "PNG": ".png", "JPEG": ".jpg", "BMP": ".bmp"}
MISSING = "没有找到 WIA 扫描仪。请核对电源、连接和 Windows 驱动，也可导入设备软件保存的 PDF 或图片。"


@dataclass(frozen=True)
class DeviceStatus:
    count: int
    message: str


@dataclass(frozen=True)
class Capture:
    path: Path
    width: int
    height: int
    pages: int


def _error(code):
    return {
        0x80210003: "扫描仪缺纸，请放好纸张再试。",
        0x80210002: "扫描仪卡纸，请按设备提示处理。",
        0x80210005: "扫描仪已离线，请检查连接。",
        0x80210006: "扫描仪正忙，请稍后再试。",
        0x8021000A: "扫描仪未能与系统通信，请检查驱动与连接。",
        0x80210015: MISSING,
        0x80040154: "系统未注册 Windows 图像采集组件。可以直接导入扫描文件。",
        0x80070005: "无法访问扫描设备或原稿目录，请检查权限。",
    }.get(code, f"Windows 采集失败（0x{code:08X}）。请检查扫描仪和 WIA 服务，或改用文件导入。")


@contextmanager
def _windows():
    if sys.platform != "win32":
        raise ValueError("连接扫描仪需要 Windows。可通过文件导入 PDF 或图片。")
    try:
        import pythoncom
        from win32com.client.dynamic import Dispatch
    except ImportError as exc:
        raise ValueError("缺少 Windows 采集组件，请解压完整便携包或安装桌面版依赖。") from exc
    # 设备驱动与弹窗的 COM 对象只在同一个 STA 工作线程使用。
    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        try:
            yield Dispatch
        finally:
            pythoncom.CoUninitialize()
    except pythoncom.com_error as exc:
        inner = exc.excepinfo[-1] if exc.excepinfo else None
        code = (inner or exc.hresult) & 0xFFFFFFFF
        raise ValueError(_error(code)) from exc


def _count(dispatch):
    manager = dispatch("WIA.DeviceManager")
    return sum(1 for device in manager.DeviceInfos if device.Type == SCANNER)


def status() -> DeviceStatus:
    try:
        with _windows() as dispatch:
            n = _count(dispatch)
    except (OSError, ValueError) as exc:
        return DeviceStatus(0, str(exc))
    return DeviceStatus(n, f"Windows 检测到 {n} 台 WIA 扫描仪。" if n else MISSING)


def _validate(image, path):
    """按实际内容确认格式，再读一遍像素。保留驱动交付的原始字节和多页 TIFF。"""
    image.SaveFile(str(path))
    try:
        with Image.open(path, formats=tuple(SUPPORTED)) as picture:
            count = getattr(picture, "n_frames", 1)
            if not 1 <= count <= 100:
                raise ValueError("单次采集请控制在 100 页以内，可用设备软件保存后分段识别。")
            kind = picture.format
            width, height = picture.size
            for n in range(count):
                picture.seek(n)
                if picture.width * picture.height > MAX_INPUT_PIXELS:
                    raise ValueError("图纸超过 8600 万像素，请降低扫描分辨率或分区采集。")
                picture.load()
        return SUPPORTED[kind], width, height, count
    except (UnidentifiedImageError, Image.DecompressionBombError, EOFError, OSError) as exc:
        raise ValueError("设备返回的画面过大或无法完整读取。请改用设备软件导出 TIFF、PNG 或 PDF。") from exc


def store(image, directory) -> Capture:
    """校验通过才在输出目录发布。不同驱动返回的格式按内容识别，不重复压缩。"""
    import tempfile

    folder = Path(directory)
    folder.mkdir(exist_ok=True, parents=True)
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("原稿目录是链接，请选择其他输出目录。")
    with tempfile.TemporaryDirectory(dir=folder, prefix=".scanner-") as temp:
        original = Path(temp) / "device.tif"
        suffix, width, height, pages = _validate(image, original)
        name = "图纸扫描_" + datetime.now().strftime("%Y%m%d_%H%M%S") + suffix
        saved = publish_copy(folder / name, original.rename)
    return Capture(saved, width, height, pages)


def _acquire(dispatch, folder):
    if not _count(dispatch):
        raise ValueError(MISSING)
    folder = Path(folder)
    if folder.is_junction() or folder.is_symlink():
        raise ValueError("原稿目录是链接，请选择其他输出目录。")
    # 先确认目录可写，避免进纸后才发现没有保存权限。
    import tempfile

    folder.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".access-"):
        pass
    dialog = dispatch("WIA.CommonDialog")
    # 只允许扫描仪，保留颜色，优先质量，显示选择及扫描界面，允许正常取消。
    result = dialog.ShowAcquireImage(SCANNER, 0, MAXIMIZE_QUALITY, TIFF, True, True, False)
    if result is None:
        return None
    return store(result, folder)


def acquire(folder: Path) -> Capture | None:
    with _windows() as dispatch:
        return _acquire(dispatch, folder)
