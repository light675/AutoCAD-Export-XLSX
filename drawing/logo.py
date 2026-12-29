# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""内部出表与客户报价共用的公司标志内容检查。上传限制由 HTTP 入口执行。"""

from __future__ import annotations

from pathlib import Path


def verify_logo(path: str | Path) -> None:
    from PIL import Image

    try:
        with Image.open(path) as image:
            if image.format not in ("PNG", "JPEG") or image.width * image.height > 30_000_000:
                raise ValueError("请使用 3000 万像素以内的 PNG 或 JPEG 公司标志。")
            image.verify()
    except Image.DecompressionBombError as exc:
        raise ValueError("请使用 3000 万像素以内的 PNG 或 JPEG 公司标志。") from exc
    except (OSError, SyntaxError) as exc:
        # Pillow 在 PNG 块的 CRC 校验失败时会抛出 SyntaxError。
        raise ValueError("公司标志无法读取，请重新选择 PNG 或 JPEG。") from exc
