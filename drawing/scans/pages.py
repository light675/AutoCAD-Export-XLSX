# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""按页读取位图或 PDF，限制内存峰值。不提取附件、脚本或外部资源。"""

from __future__ import annotations

import math
import threading
from collections.abc import Iterator
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from .types import MAX_SIDE, SCAN_SUFFIXES, ScanSettings, Word

_PDF_LOCK = threading.RLock()

MAX_PIXELS = 24_000_000
MAX_INPUT_PIXELS = 86_000_000


def scale_limit(w, h) -> float:
    if not all(math.isfinite(v) and v > 0 for v in (w, h)):
        raise ValueError("扫描页尺寸无效。")
    return min(1.0, MAX_SIDE / max(w, h), math.sqrt(MAX_PIXELS / (w * h)))


def opaque(img: Image.Image) -> Image.Image:
    if "A" in img.getbands() or "transparency" in img.info:
        rgba = img.convert("RGBA")
        white = Image.new("RGB", img.size, "white")
        white.paste(rgba, mask=rgba.getchannel("A"))
        return white
    return img.convert("RGB")


def images(path: Path, settings: ScanSettings) -> Iterator[tuple[int, int, Image.Image]]:
    """依次返回原始页码、总页数和 RGB 页面。调用方可以在下一页开始前释放像素。"""
    for number, count, image, _ in frames(path, settings, extract_text=False):
        yield number, count, image


def frames(
    path: Path, settings: ScanSettings, *, extract_text: bool = True
) -> Iterator[tuple[int, int, Image.Image, list[Word]]]:
    """每次只将一页移交给解析层。PDF 原文或 OCR 两者选一，防止尺寸和数量翻倍。"""
    settings.validate()
    if path.suffix.casefold() not in SCAN_SUFFIXES:
        raise ValueError("请选择 PDF 或受支持的扫描图片。")
    if path.suffix.casefold() == ".pdf":
        yield from _pdf_pages(
            path, settings, extract_text and settings.pdf_text and settings.rotation == "auto"
        )
        return
    try:
        with Image.open(path, formats=("PNG", "JPEG", "BMP", "TIFF", "WEBP")) as src:
            count = src.n_frames if src.format == "TIFF" else 1
            for n in settings.pages(count):
                src.seek(n - 1)
                if src.width * src.height > MAX_INPUT_PIXELS:
                    raise ValueError("单页超过 8600 万像素，请先缩小图片。")
                img = ImageOps.exif_transpose(src)
                scale = scale_limit(*img.size)
                if scale < 1:
                    img.thumbnail(
                        (max(1, int(scale * img.width)), max(1, int(scale * img.height))),
                        Image.Resampling.LANCZOS,
                    )
                yield n, count, opaque(img), []
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, EOFError) as exc:
        raise ValueError("图片损坏、尺寸过大或格式无法读取，请重新扫描或转存为 PNG。") from exc


def _render(doc, n, dpi, extract_text):
    from .pdf_text import native_words

    page = doc[n - 1]
    try:
        w, h = page.get_size()
        scale = dpi / 72
        scale *= scale_limit(w * scale, h * scale)
        bitmap = page.render(scale=scale, draw_annots=True)
        try:
            image = bitmap.to_pil().convert("RGB")
            words = native_words(page, bitmap, image) if extract_text else []
            return image, words
        finally:
            bitmap.close()
    finally:
        page.close()


def _pdf_pages(path: Path, settings: ScanSettings, extract_text: bool):
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ValueError("缺少 PDF 渲染组件，请安装扫描依赖或解压完整程序包。") from exc
    # PDFium 在进程内不支持并发调用。只锁文档操作，调用方可在锁外做 OCR 和导出。
    try:
        with _PDF_LOCK:
            doc = pdfium.PdfDocument(path)
        try:
            with _PDF_LOCK:
                count = len(doc)
            for n in settings.pages(count):
                with _PDF_LOCK:
                    image, words = _render(doc, n, settings.dpi, extract_text)
                yield n, count, image, words
        finally:
            with _PDF_LOCK:
                doc.close()
    except pdfium.PdfiumError as exc:
        raise ValueError("PDF 无法读取。请检查文件完整性、密码保护和页码。") from exc
