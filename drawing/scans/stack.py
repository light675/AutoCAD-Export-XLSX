# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""将分次扫描的图片按用户选择的顺序组成独立多页 TIFF，逐页处理和回读。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from PIL.TiffImagePlugin import AppendingTiffWriter

from drawing.files import publish_copy

from .pages import MAX_INPUT_PIXELS, opaque
from .types import MAX_PAGES, SCAN_SUFFIXES

RASTER = SCAN_SUFFIXES - {".pdf"}
# 经典 TIFF 使用 32 位偏移。留出编码器缓冲和压缩后可能膨胀的空间。
MAX_RAW = 1500 * 1024 * 1024


class _PageWriter(AppendingTiffWriter):
    """每页用 newFrame 完整提交。Pillow 12 在对象释放时可能二次访问已关闭的外部流。"""

    def close(self):
        stream = getattr(self, "f", None)
        if stream is not None and not stream.closed:
            super().close()


def _state(path):
    if not path.is_file() or path.suffix.lower() not in RASTER or path.is_symlink():
        raise ValueError("合并仅支持本机原始图片。PDF 请作为单独文件加入工作台。")
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _write(path, inputs, progress):
    dims = []
    volume = 0
    with path.open("w+b") as stream, _PageWriter(stream, new=True) as dest:
        for i, source in enumerate(inputs, 1):
            with Image.open(source, formats=("PNG", "JPEG", "TIFF", "BMP", "WEBP")) as src:
                count = getattr(src, "n_frames", 1)
                if count != 1 and src.format != "TIFF":
                    raise ValueError("动画图片不支持合并，请另存为静态图片。")
                if len(dims) + count > MAX_PAGES:
                    raise ValueError(f"合并后超过 {MAX_PAGES} 页，请分成多批。")
                for n in range(count):
                    src.seek(n)
                    pixels = src.width * src.height
                    if pixels > MAX_INPUT_PIXELS:
                        raise ValueError(f"第 {i} 个文件的第 {n + 1} 页过大，请先降低分辨率。")
                    volume += 3 * pixels
                    if volume > MAX_RAW:
                        raise ValueError("合并图像过大。请按房间拆分，或分开加入工作台。")
                    if progress:
                        progress(f"合并文件 {i} / {len(inputs)}，正在写入第 {len(dims) + 1} 页…")
                    with ImageOps.exif_transpose(src) as page, opaque(page) as rgb:
                        rgb.save(dest, format="TIFF", compression="tiff_lzw")
                        dims.append(rgb.size)
                        dest.newFrame()
    if progress:
        progress(f"正在回读 {len(dims)} 页原稿…")
    with Image.open(path, formats=("TIFF",)) as saved:
        if saved.n_frames != len(dims):
            raise ValueError("合并后页数不一致，已停止写入。")
        for j, size in enumerate(dims):
            saved.seek(j)
            saved.load()
            if saved.size != size:
                raise ValueError(f"合并后第 {j + 1} 页尺寸不一致，已停止写入。")


def merge_images(paths, directory, *, progress=None):
    files = tuple(Path(p) for p in paths)
    if not 2 <= len(files) <= MAX_PAGES or len(files) != len(set(files)):
        raise ValueError(f"请按页序选择 2 至 {MAX_PAGES} 张不同的扫描图片。")
    folder = Path(directory)
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("原稿目录是链接，请选择其他输出目录。")
    initial = [_state(p) for p in files]

    def write(path):
        try:
            _write(path, files, progress)
        except (Image.DecompressionBombError, UnidentifiedImageError, EOFError) as exc:
            raise ValueError("图片过大或无法完整读取，请重新选择原稿。") from exc
        if initial != [_state(p) for p in files]:
            raise ValueError("合并期间原稿有变化，请核对页序后重新合并。")

    name = "合并扫描_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".tif"
    return publish_copy(folder / name, write)
