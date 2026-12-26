# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""生成不含用户信息的扫描件样例，供离线体验及发布前回归使用。"""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def chinese_font(size: int, font_path: str | Path | None = None):
    fonts = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts"
    for path in (
        font_path,
        fonts / "msyh.ttc",
        fonts / "simhei.ttf",
        fonts / "simsun.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ):
        if path and Path(path).is_file():
            return ImageFont.truetype(str(path), size)
    raise ValueError("生成中文示例需要本机安装中文字体。")


def sample_scan(font_path=None) -> Image.Image:
    """固定测试四行板件和一条图外手写式标注。"""
    page = Image.new("RGB", (1600, 920), "white")
    draw = ImageDraw.Draw(page)
    title = chinese_font(54, font_path)
    body = chinese_font(38, font_path)
    ink = (25, 39, 52)
    draw.text((800, 110), "玄关柜板件明细表", font=title, fill=ink, anchor="mm")
    columns = [84, 300, 604, 838, 1060, 1270, 1516]
    data = [
        ("编号", "板件名称", "长度", "宽度", "厚度", "数量"),
        ("G01", "左侧板", "1800", "400", "18", "1"),
        ("G02", "右侧板", "1800", "400", "18", "1"),
        ("G03", "活动层板", "764", "360", "18", "3"),
        ("G04", "背板", "1800", "800", "9", "1"),
    ]
    for i, row in enumerate(data):
        top = 208 + 104 * i
        for x1, x2, value in zip(columns, columns[1:], row):
            draw.rectangle(
                (x1, top, x2, top + 104), fill="#e3ebef" if i == 0 else "white", outline=ink, width=2
            )
            draw.text(((x1 + x2) // 2, top + 50), value, fill=ink, font=body, anchor="mm")
    draw.text((100, 803), "G05  底板  764×400×18=1", font=body, fill=ink, anchor="lm")
    return page
