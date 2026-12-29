# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""参考图片仅提供色彩、分格和造型线索。无标尺的像素不参与毫米计算。"""

from __future__ import annotations

import base64
import io
from contextlib import closing

from PIL import Image

from drawing.contracts.formats import MAX_FILE
from drawing.files import checksum
from drawing.scans.pages import images
from drawing.scans.types import SCAN_SUFFIXES, ScanSettings

REFERENCE = SCAN_SUFFIXES | {".dxf", ".dwg"}


def picture(path, *, page=1, expected="", include_image=False):
    if (
        path.suffix.lower() not in SCAN_SUFFIXES
        or type(page) is not int
        or page < 1
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_nlink != 1
        or not 0 < path.stat().st_size <= MAX_FILE
    ):
        raise ValueError("请选择不超过 32 MiB 的参考图或 PDF，并填写正整数页码。")
    digest = checksum(path)
    if expected and digest != expected:
        raise ValueError("图片已变化，请重新查看。")
    with closing(images(path, ScanSettings(first=page, last=page, dpi=120))) as stream:
        _, pages, img = next(stream)
    with img:
        img.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        thumb = img.resize((80, 80)).quantize(colors=5).convert("RGB")
        colors = sorted(thumb.getcolors() or [], reverse=True)
        result = {
            "source_sha256": digest,
            "page": page,
            "pages": pages,
            "width": img.width,
            "height": img.height,
            "palette": [f"#{r:02X}{g:02X}{b:02X}" for _, (r, g, b) in colors],
            "scope": "图片只作外观参考。不得用像素换算现场尺寸或推断工艺。其余页面须单独核对。",
        }
        if include_image:
            for side in (1280, 960, 640, 400):
                img.thumbnail((side, side), Image.Resampling.LANCZOS)
                stream = io.BytesIO()
                clean = Image.new("RGB", img.size)
                clean.paste(img)
                clean.save(stream, "JPEG", quality=82, optimize=True)
                if stream.tell() <= 160 * 1024:
                    result.update(
                        width=img.width,
                        height=img.height,
                        mime="image/jpeg",
                        data=base64.b64encode(stream.getvalue()).decode("ascii"),
                    )
                    break
            else:
                raise ValueError("参考图细节过多，请提供局部图片。")
    if checksum(path) != digest:
        raise ValueError("读取期间图片已变化，请重新查看。")
    return result
